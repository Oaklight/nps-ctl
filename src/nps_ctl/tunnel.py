"""NPS tunnel management API functions.

This module provides functions for managing tunnels on an NPS server,
including listing, adding, editing, starting, stopping, and deleting tunnels.

Supports both legacy (/index/*) and modern (/api/*) API endpoints.
The modern API eliminates the legacy 8-request fan-out for listing all
tunnel types, reducing it to a single GET request.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, cast

from .exceptions import NPSAPIError
from .types import TunnelInfo
from .utils import (
    extract_api_item,
    extract_api_items,
    fetch_all_api_pages,
    fetch_all_pages,
)

if TYPE_CHECKING:
    from .base import NPSClient

logger = logging.getLogger(__name__)

# NPS legacy API requires the 'type' parameter to return tunnel results, and
# filters on exact mode equality. When no type is specified, we query all
# known types and merge. djylb/nps (the fork this project deploys) rewrites
# socks5 and httpProxy tunnels to ``mixProxy`` on store since v0.30, so that
# mode must be queried explicitly; older ehang-io servers simply return no
# rows for it.
TUNNEL_TYPES = (
    "tcp",
    "udp",
    "socks5",
    "httpProxy",
    "mixProxy",
    "secret",
    "p2p",
    "file",
)

MIX_PROXY = "mixProxy"

# Types that djylb/nps stores under the ``mixProxy`` mode.
MIX_PROXY_ALIASES = ("socks5", "httpProxy")


# Modes NPS 0.35 no longer accepts on create: P2P was merged into ``secret``
# and ``file`` became a client-reported virtual backend plus a TCP tunnel.
REMOVED_IN_NEW_GENERATION = {"p2p": "secret", "file": None}


def adapt_tunnel_type(nps: NPSClient, tunnel_type: str) -> str:
    """Return the tunnel type to send to this server.

    On NPS 0.34 the type is sent unchanged. On NPS 0.35 ``p2p`` is created as
    ``secret`` (its replacement, same password), and ``file`` cannot be
    created at all.

    Args:
        nps: The server client.
        tunnel_type: Requested tunnel type.

    Returns:
        The type to send.

    Raises:
        NPSAPIError: If the type no longer exists on this server.
    """
    if tunnel_type not in REMOVED_IN_NEW_GENERATION or not nps.is_new_generation:
        return tunnel_type
    replacement = REMOVED_IN_NEW_GENERATION[tunnel_type]
    if replacement is None:
        raise NPSAPIError(
            f"Tunnel type '{tunnel_type}' cannot be created on NPS 0.35 or "
            f"later ({nps.base_url}); the client reports it as a virtual "
            "backend with a TCP tunnel"
        )
    logger.info(
        f"{nps.base_url}: tunnel type '{tunnel_type}' is '{replacement}' on NPS 0.35"
    )
    return replacement


def canonical_tunnel_mode(tunnel: TunnelInfo) -> str:
    """Return the mode used to compare a tunnel across NPS builds.

    djylb/nps stores socks5 and httpProxy tunnels under ``mixProxy``, while
    older builds report those modes directly. Raw modes would make the same
    tunnel look different on two edges of a mixed cluster.
    """
    mode = tunnel.get("Mode", "")
    return MIX_PROXY if mode in MIX_PROXY_ALIASES else mode


def tunnel_matches_type(tunnel: TunnelInfo, tunnel_type: str) -> bool:
    """Return whether a tunnel matches a type filter.

    ``socks5`` and ``httpProxy`` tunnels are stored as ``mixProxy`` by
    djylb/nps. When the server reports the ``Socks5Proxy``/``HttpProxy``
    flags they distinguish the two; when neither is set, a ``mixProxy`` row
    matches either alias.
    """
    if not tunnel_type:
        return True
    mode = tunnel.get("Mode", "")
    if mode == tunnel_type:
        return True
    if mode != MIX_PROXY:
        return False
    if tunnel_type == MIX_PROXY:
        return True
    if tunnel_type not in MIX_PROXY_ALIASES:
        return False
    if not (tunnel.get("Socks5Proxy") or tunnel.get("HttpProxy")):
        return True
    if tunnel_type == "socks5":
        return bool(tunnel.get("Socks5Proxy"))
    return bool(tunnel.get("HttpProxy"))


def _filter_tunnels(tunnels: list[TunnelInfo], tunnel_type: str) -> list[TunnelInfo]:
    """Filter by type and drop duplicate IDs from a multi-query merge."""
    seen: set[int] = set()
    filtered: list[TunnelInfo] = []
    for tunnel in tunnels:
        if not tunnel_matches_type(tunnel, tunnel_type):
            continue
        tunnel_id = tunnel.get("Id")
        if tunnel_id:
            if tunnel_id in seen:
                continue
            seen.add(tunnel_id)
        filtered.append(tunnel)
    return filtered


# Concurrent per-type queries per edge on the legacy API. Cluster-wide
# listings already fan out across edges, so keep this modest.
LEGACY_TYPE_WORKERS = 4


# --- Public API (dispatch to v1/v2) ---


def list_tunnels(
    nps: NPSClient,
    client_id: int | None = None,
    tunnel_type: str = "",
    search: str = "",
    offset: int = 0,
    limit: int = 100,
    paginate: bool = True,
) -> list[TunnelInfo]:
    """List tunnels.

    The legacy NPS API requires a 'type' parameter to return results. When
    ``tunnel_type`` is empty, the legacy path queries all known tunnel types
    and merges the results (8 requests). The modern API handles this in a
    single request.

    Args:
        nps: NPSClient instance.
        client_id: Filter by client ID (None for all).
        tunnel_type: Filter by type ("tcp", "udp", "socks5", "httpProxy",
            "secret", "p2p", "file"). Empty string queries all types.
        search: Search keyword.
        offset: Pagination offset.
        limit: Page size when paginating.
        paginate: Fetch every page. Set False for a single request.

    Returns:
        List of tunnel information dictionaries.
    """
    if nps.is_modern:
        return _list_tunnels_v2(
            nps, client_id, tunnel_type, search, offset, limit, paginate
        )
    return _list_tunnels_v1(
        nps, client_id, tunnel_type, search, offset, limit, paginate
    )


def get_tunnel(nps: NPSClient, tunnel_id: int) -> TunnelInfo | None:
    """Get a single tunnel by ID.

    Args:
        nps: NPSClient instance.
        tunnel_id: The tunnel ID.

    Returns:
        Tunnel information or None if not found.
    """
    if nps.is_modern:
        return _get_tunnel_v2(nps, tunnel_id)
    return _get_tunnel_v1(nps, tunnel_id)


def add_tunnel(
    nps: NPSClient,
    client_id: int,
    tunnel_type: str,
    port: int = 0,
    target: str = "",
    remark: str = "",
    password: str = "",
    server_ip: str = "",
    flow_limit: str = "",
    time_limit: str = "",
    local_proxy: int = 0,
    local_path: str = "",
    strip_pre: str = "",
    auth: str = "",
) -> bool:
    """Add a new tunnel.

    Args:
        nps: NPSClient instance.
        client_id: The client ID.
        tunnel_type: Tunnel type ("tcp", "udp", "socks5", "httpProxy",
            "secret", "p2p", "file").
        port: Server port (0 or negative for auto-assign).
        target: Target address (e.g., "127.0.0.1:8080"). Supports
            multiple targets separated by newlines.
        remark: Tunnel remark.
        password: Tunnel password (for socks5/httpProxy).
        server_ip: Server IP address.
        flow_limit: Flow limit in MB (empty for unlimited).
        time_limit: Time limit (empty for unlimited).
        local_proxy: Enable local proxy (0=no, 1=yes).
        local_path: Local path (for file service).
        strip_pre: URL prefix stripping.
        auth: HTTP Basic Auth credentials (format: "user1=pass1\\nuser2=pass2").

    Returns:
        True if successful.
    """
    tunnel_type = adapt_tunnel_type(nps, tunnel_type)
    if nps.is_modern:
        return _add_tunnel_v2(
            nps,
            client_id,
            tunnel_type,
            port,
            target,
            remark,
            password,
            server_ip,
            flow_limit,
            time_limit,
            local_proxy,
            local_path,
            strip_pre,
            auth,
        )
    return _add_tunnel_v1(
        nps,
        client_id,
        tunnel_type,
        port,
        target,
        remark,
        password,
        server_ip,
        flow_limit,
        time_limit,
        local_proxy,
        local_path,
        strip_pre,
        auth,
    )


def edit_tunnel(
    nps: NPSClient,
    tunnel_id: int,
    client_id: int,
    tunnel_type: str,
    port: int = 0,
    target: str = "",
    remark: str = "",
    password: str = "",
    server_ip: str = "",
    flow_limit: str = "",
    time_limit: str = "",
    local_proxy: int = 0,
    local_path: str = "",
    strip_pre: str = "",
    auth: str = "",
    *,
    enable_socks5: bool | None = None,
    enable_http: bool | None = None,
) -> bool:
    """Edit an existing tunnel.

    Args:
        nps: NPSClient instance.
        tunnel_id: The tunnel ID to edit.
        client_id: The client ID.
        tunnel_type: Tunnel type.
        port: Server port.
        target: Target address.
        remark: Tunnel remark.
        password: Tunnel password.
        server_ip: Server IP address.
        flow_limit: Flow limit in MB (empty for unlimited).
        time_limit: Time limit (empty for unlimited).
        local_proxy: Enable local proxy (0=no, 1=yes).
        local_path: Local path (for file service).
        strip_pre: URL prefix stripping.
        auth: HTTP Basic Auth credentials (format: "user1=pass1\\nuser2=pass2").
        enable_socks5: Keep the socks5 flag for proxy modes (None to omit).
        enable_http: Keep the HTTP proxy flag for proxy modes (None to omit).

    Returns:
        True if successful.
    """
    if nps.is_modern:
        return _edit_tunnel_v2(
            nps,
            tunnel_id,
            client_id,
            tunnel_type,
            port,
            target,
            remark,
            password,
            server_ip,
            flow_limit,
            time_limit,
            local_proxy,
            local_path,
            strip_pre,
            auth,
            enable_socks5,
            enable_http,
        )
    return _edit_tunnel_v1(
        nps,
        tunnel_id,
        client_id,
        tunnel_type,
        port,
        target,
        remark,
        password,
        server_ip,
        flow_limit,
        time_limit,
        local_proxy,
        local_path,
        strip_pre,
        auth,
        enable_socks5,
        enable_http,
    )


def del_tunnel(nps: NPSClient, tunnel_id: int) -> bool:
    """Delete a tunnel.

    Args:
        nps: NPSClient instance.
        tunnel_id: The tunnel ID to delete.

    Returns:
        True if successful.
    """
    if nps.is_modern:
        return _del_tunnel_v2(nps, tunnel_id)
    return _del_tunnel_v1(nps, tunnel_id)


def start_tunnel(nps: NPSClient, tunnel_id: int) -> bool:
    """Start a tunnel.

    Args:
        nps: NPSClient instance.
        tunnel_id: The tunnel ID to start.

    Returns:
        True if successful.
    """
    if nps.is_modern:
        return _start_tunnel_v2(nps, tunnel_id)
    return _start_tunnel_v1(nps, tunnel_id)


def stop_tunnel(nps: NPSClient, tunnel_id: int) -> bool:
    """Stop a tunnel.

    Args:
        nps: NPSClient instance.
        tunnel_id: The tunnel ID to stop.

    Returns:
        True if successful.
    """
    if nps.is_modern:
        return _stop_tunnel_v2(nps, tunnel_id)
    return _stop_tunnel_v1(nps, tunnel_id)


# --- Legacy API (v1) ---


def _list_tunnels_by_type_v1(
    nps: NPSClient,
    tunnel_type: str,
    client_id: int | None = None,
    search: str = "",
    offset: int = 0,
    limit: int = 100,
    paginate: bool = True,
) -> list[TunnelInfo]:
    """List tunnels of a specific type (legacy API)."""
    data: dict[str, Any] = {
        "type": tunnel_type,
        "search": search,
        "offset": offset,
        "limit": limit,
    }
    if client_id is not None:
        data["client_id"] = client_id
    if not paginate:
        result = nps.request("/index/gettunnel", method="POST", data=data)
        return result.get("rows", [])
    rows = fetch_all_pages(nps, "/index/gettunnel", data, limit=limit)
    return cast(list[TunnelInfo], rows)


def _list_tunnels_v1(
    nps: NPSClient,
    client_id: int | None,
    tunnel_type: str,
    search: str,
    offset: int,
    limit: int,
    paginate: bool,
) -> list[TunnelInfo]:
    if tunnel_type:
        types = [tunnel_type]
        if tunnel_type in MIX_PROXY_ALIASES:
            # djylb/nps stores socks5/httpProxy as mixProxy; query both so
            # the same filter also works on older ehang-io servers.
            types.append(MIX_PROXY)
        rows: list[TunnelInfo] = []
        for kind in types:
            rows.extend(
                _list_tunnels_by_type_v1(
                    nps,
                    kind,
                    client_id=client_id,
                    search=search,
                    offset=offset,
                    limit=limit,
                    paginate=paginate,
                )
            )
        return _filter_tunnels(rows, tunnel_type)

    # Query all tunnel types and merge results (8 requests); mixProxy covers
    # socks5/httpProxy tunnels on djylb/nps. Each legacy request is
    # stateless, so the per-type queries run concurrently; ``map`` keeps
    # results in TUNNEL_TYPES order.
    def fetch_type(t: str) -> list[TunnelInfo]:
        return _list_tunnels_by_type_v1(
            nps,
            t,
            client_id=client_id,
            search=search,
            offset=offset,
            limit=limit,
            paginate=paginate,
        )

    all_tunnels: list[TunnelInfo] = []
    with ThreadPoolExecutor(max_workers=LEGACY_TYPE_WORKERS) as executor:
        for tunnels in executor.map(fetch_type, TUNNEL_TYPES):
            all_tunnels.extend(tunnels)
    return _filter_tunnels(all_tunnels, "")


def _get_tunnel_v1(nps: NPSClient, tunnel_id: int) -> TunnelInfo | None:
    result = nps.request("/index/getonetunnel", method="POST", data={"id": tunnel_id})
    if result.get("status") == 1:
        return result.get("data")
    return None


def _add_tunnel_v1(
    nps: NPSClient,
    client_id: int,
    tunnel_type: str,
    port: int,
    target: str,
    remark: str,
    password: str,
    server_ip: str,
    flow_limit: str,
    time_limit: str,
    local_proxy: int,
    local_path: str,
    strip_pre: str,
    auth: str,
) -> bool:
    data: dict[str, Any] = {
        "client_id": client_id,
        "type": tunnel_type,
        "port": port,
        "target": target,
        "remark": remark,
        "password": password,
        "auth": auth,
    }
    if server_ip:
        data["server_ip"] = server_ip
    if flow_limit:
        data["flow_limit"] = flow_limit
    if time_limit:
        data["time_limit"] = time_limit
    if local_proxy:
        data["local_proxy"] = local_proxy
    if local_path:
        data["local_path"] = local_path
    if strip_pre:
        data["strip_pre"] = strip_pre
    result = nps.request("/index/add", method="POST", data=data)
    return result.get("status") == 1


def _edit_tunnel_v1(
    nps: NPSClient,
    tunnel_id: int,
    client_id: int,
    tunnel_type: str,
    port: int,
    target: str,
    remark: str,
    password: str,
    server_ip: str,
    flow_limit: str,
    time_limit: str,
    local_proxy: int,
    local_path: str,
    strip_pre: str,
    auth: str,
    enable_socks5: bool | None,
    enable_http: bool | None,
) -> bool:
    data: dict[str, Any] = {
        "id": tunnel_id,
        "client_id": client_id,
        "type": tunnel_type,
        "port": port,
        "target": target,
        "remark": remark,
        "password": password,
        "auth": auth,
    }
    if server_ip:
        data["server_ip"] = server_ip
    if flow_limit:
        data["flow_limit"] = flow_limit
    if time_limit:
        data["time_limit"] = time_limit
    if local_proxy:
        data["local_proxy"] = local_proxy
    if local_path:
        data["local_path"] = local_path
    if strip_pre:
        data["strip_pre"] = strip_pre
    if enable_socks5 is not None:
        data["enable_socks5"] = enable_socks5
    if enable_http is not None:
        data["enable_http"] = enable_http
    result = nps.request("/index/edit", method="POST", data=data)
    return result.get("status") == 1


def _del_tunnel_v1(nps: NPSClient, tunnel_id: int) -> bool:
    result = nps.request("/index/del", method="POST", data={"id": tunnel_id})
    return result.get("status") == 1


def _start_tunnel_v1(nps: NPSClient, tunnel_id: int) -> bool:
    result = nps.request("/index/start", method="POST", data={"id": tunnel_id})
    return result.get("status") == 1


def _stop_tunnel_v1(nps: NPSClient, tunnel_id: int) -> bool:
    result = nps.request("/index/stop", method="POST", data={"id": tunnel_id})
    return result.get("status") == 1


# --- Modern API (v2) ---


def _normalize_ports(value: Any) -> str:
    """Normalize a modern ``ports`` value to the legacy string form.

    djylb/nps builds through v0.34.8 expose only ``port`` in the tunnel
    payload; this keeps the normalized shape stable if a build adds a
    multi-port ``ports`` list or range.
    """
    if isinstance(value, (list, tuple)):
        return ",".join(str(port) for port in value)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, str):
        return value
    return ""


def _normalize_tunnel(item: dict[str, Any]) -> TunnelInfo:
    """Normalize modern API tunnel response to legacy TunnelInfo format.

    Args:
        item: Tunnel data from modern API response.

    Returns:
        TunnelInfo dict with PascalCase keys matching legacy format.
    """
    client_data = item.get("client") or {}
    target_str = item.get("target", "")

    return {
        "Id": item.get("id", 0),
        "Port": item.get("port", 0),
        "ServerIp": item.get("server_ip", ""),
        "Mode": item.get("mode", ""),
        "Status": item.get("status", False),
        "RunStatus": item.get("run_status", False),
        "Remark": item.get("remark", ""),
        "Password": item.get("password", ""),
        "TargetAddr": target_str,
        "NoStore": item.get("no_store", False),
        "LocalPath": item.get("local_path", ""),
        "StripPre": item.get("strip_pre", ""),
        "Ports": _normalize_ports(item.get("ports", "")),
        "Socks5Proxy": item.get(
            "enable_socks5", item.get("socks5_proxy", item.get("Socks5Proxy", False))
        ),
        "HttpProxy": item.get(
            "enable_http", item.get("http_proxy", item.get("HttpProxy", False))
        ),
        "Flow": {
            "InletFlow": item.get("service_in_bytes", 0),
            "ExportFlow": item.get("service_out_bytes", 0),
        },
        "Client": {
            "Id": client_data.get("id", 0),
            "Remark": client_data.get("remark", ""),
            "VerifyKey": client_data.get("verify_key", ""),
            "Status": client_data.get("status", False),
            "IsConnect": client_data.get("is_connect", False),
        },
        "Target": {"TargetStr": target_str},
        "UserAuth": {"Content": item.get("auth", ""), "AccountMap": {}},
    }


def _list_tunnels_v2(
    nps: NPSClient,
    client_id: int | None,
    tunnel_type: str,
    search: str,
    offset: int,
    limit: int,
    paginate: bool,
) -> list[TunnelInfo]:
    # Modern API returns all tunnel types in a single request
    params: dict[str, Any] = {"offset": offset, "limit": limit}
    if search:
        params["search"] = search
    if client_id is not None:
        params["client_id"] = client_id
    alias_filter = tunnel_type in MIX_PROXY_ALIASES or tunnel_type == MIX_PROXY
    if tunnel_type and not alias_filter:
        params["mode"] = tunnel_type
    if not paginate:
        resp = nps.api_request("GET", "/api/tunnels", params=params)
        rows = [_normalize_tunnel(i) for i in extract_api_items(resp)]
    else:
        rows = [
            _normalize_tunnel(i)
            for i in fetch_all_api_pages(nps, "/api/tunnels", params, limit=limit)
        ]
    # Filter proxy modes locally so socks5/httpProxy/mixProxy resolve the
    # same way whether the server stores the mode or its alias.
    return _filter_tunnels(rows, tunnel_type)


def _get_tunnel_v2(nps: NPSClient, tunnel_id: int) -> TunnelInfo | None:
    resp = nps.api_request("GET", f"/api/tunnels/{tunnel_id}")
    item = extract_api_item(resp)
    if item is None:
        return None
    return _normalize_tunnel(item)


def _add_tunnel_v2(
    nps: NPSClient,
    client_id: int,
    tunnel_type: str,
    port: int,
    target: str,
    remark: str,
    password: str,
    server_ip: str,
    flow_limit: str,
    time_limit: str,
    local_proxy: int,
    local_path: str,
    strip_pre: str,
    auth: str,
) -> bool:
    data: dict[str, Any] = {
        "client_id": client_id,
        "mode": tunnel_type,
        "port": port,
        "target": target,
        "remark": remark,
        "password": password,
        "auth": auth,
    }
    if server_ip:
        data["server_ip"] = server_ip
    if flow_limit:
        data["flow_limit_total_bytes"] = int(flow_limit) * 1024 * 1024
    if time_limit:
        data["expire_at"] = time_limit
    if local_proxy:
        data["local_proxy"] = bool(local_proxy)
    if local_path:
        data["local_path"] = local_path
    if strip_pre:
        data["strip_pre"] = strip_pre
    resp = nps.api_request("POST", "/api/tunnels", data=data)
    return resp.get("data") is not None


def _edit_tunnel_v2(
    nps: NPSClient,
    tunnel_id: int,
    client_id: int,
    tunnel_type: str,
    port: int,
    target: str,
    remark: str,
    password: str,
    server_ip: str,
    flow_limit: str,
    time_limit: str,
    local_proxy: int,
    local_path: str,
    strip_pre: str,
    auth: str,
    enable_socks5: bool | None,
    enable_http: bool | None,
) -> bool:
    data: dict[str, Any] = {
        "client_id": client_id,
        "mode": tunnel_type,
        "port": port,
        "target": target,
        "remark": remark,
        "password": password,
        "auth": auth,
    }
    if server_ip:
        data["server_ip"] = server_ip
    if flow_limit:
        data["flow_limit_total_bytes"] = int(flow_limit) * 1024 * 1024
    if time_limit:
        data["expire_at"] = time_limit
    if local_proxy:
        data["local_proxy"] = bool(local_proxy)
    if local_path:
        data["local_path"] = local_path
    if strip_pre:
        data["strip_pre"] = strip_pre
    if enable_socks5 is not None:
        data["enable_socks5"] = enable_socks5
    if enable_http is not None:
        data["enable_http"] = enable_http
    resp = nps.api_request(
        "POST", f"/api/tunnels/{tunnel_id}/actions/update", data=data
    )
    return resp.get("data") is not None


def _del_tunnel_v2(nps: NPSClient, tunnel_id: int) -> bool:
    resp = nps.api_request("POST", f"/api/tunnels/{tunnel_id}/actions/delete")
    return resp.get("data") is not None


def _start_tunnel_v2(nps: NPSClient, tunnel_id: int) -> bool:
    resp = nps.api_request("POST", f"/api/tunnels/{tunnel_id}/actions/start")
    return resp.get("data") is not None


def _stop_tunnel_v2(nps: NPSClient, tunnel_id: int) -> bool:
    resp = nps.api_request("POST", f"/api/tunnels/{tunnel_id}/actions/stop")
    return resp.get("data") is not None
