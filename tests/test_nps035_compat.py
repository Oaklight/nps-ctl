"""Compatibility of nps-ctl with NPS 0.34 and NPS 0.35 (issues #88-#92)."""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

import nps_ctl.cli.cmd_npc as cmd_npc
from nps_ctl import client_mgmt, host, tunnel
from nps_ctl.base import NPSClient
from nps_ctl.deploy import (
    DEFAULT_NPC_VERSION,
    DEFAULT_NPS_VERSION,
    _npc_args_shell,
    is_new_generation,
    npc_install_args,
    render_nps_conf,
    render_template,
    version_tuple,
)
from nps_ctl.exceptions import NPSAPIError

FIXTURES = Path(__file__).parent / "fixtures"
TEMPLATE = (
    Path(__file__).parents[1] / "src/nps_ctl/templates/nps.conf.template"
).read_text()
VARS = {
    "web_username": "u",
    "web_password": "p",
    "auth_key": "k",
    "auth_crypt_key": "0123456789abcdef",
    "public_vkey": "pk",
    "http_proxy_port": 30080,
    "bridge_tcp_port": 51234,
    "bridge_tls_port": 51235,
    "web_port": 25412,
}


# --- #92: response shapes of both generations -------------------------------


class FixtureNPS:
    """Legacy-API stub serving a recorded 0.34 or 0.35 response set."""

    is_modern = False

    def __init__(self, name: str):
        self.data = json.loads((FIXTURES / f"api_{name}.json").read_text())

    def request(self, endpoint, method="GET", data=None):
        if endpoint == "/client/list":
            return self.data["client_list"]
        if endpoint == "/index/hostlist":
            return self.data["hostlist"]
        if endpoint == "/index/gettunnel":
            empty = {"rows": [], "total": 0}
            return self.data["gettunnel_tcp"] if data["type"] == "tcp" else empty
        raise AssertionError(endpoint)


@pytest.mark.parametrize("name", ["nps034", "nps035"])
def test_list_readers_handle_both_generations(name):
    nps = FixtureNPS(name)

    clients = client_mgmt.list_clients(nps, paginate=False)
    hosts = host.list_hosts(nps, paginate=False)
    tunnels = tunnel.list_tunnels(nps, paginate=False)

    assert len(clients) == len(hosts) == len(tunnels) == 2
    assert hosts[0]["Target"]["TargetStr"] == "127.0.0.1:8080"
    assert tunnels[0]["Mode"] == "tcp"


def test_fixtures_record_the_known_differences():
    old = json.loads((FIXTURES / "api_nps034.json").read_text())
    new = json.loads((FIXTURES / "api_nps035.json").read_text())

    assert "TargetArr" in old["hostlist"]["rows"][0]["Target"]
    assert "TargetArr" not in new["hostlist"]["rows"][0]["Target"]
    assert "traffic" in new["client_list"] and "traffic" not in old["client_list"]
    assert "HealthCheckType" in old["gettunnel_tcp"]["rows"][0]
    assert "HealthCheckType" not in new["gettunnel_tcp"]["rows"][0]


# --- #90: nps.conf per generation -------------------------------------------


def test_034_config_is_the_template_unchanged():
    for version in (None, "v0.34.7", "0.34.10", "garbage"):
        assert render_nps_conf(TEMPLATE, VARS, version) == render_template(
            TEMPLATE, VARS
        )


def test_035_config_uses_named_level_and_drops_runmode():
    text = render_nps_conf(TEMPLATE, VARS, "v0.35.6")

    assert "log_level=warn" in text
    assert "log_level=4" not in text
    assert "runmode" not in text
    assert "bridge_tls_port=51235" in text  # deprecated, still read: unchanged
    assert text.endswith("\n") == render_template(TEMPLATE, VARS).endswith("\n")


def test_035_config_keeps_the_templates_line_endings():
    text = render_nps_conf("runmode=pro\r\nlog_level=4\r\nweb_port=1\r\n", {}, "0.35.6")

    assert text == "log_level=warn\r\nweb_port=1\r\n"


@pytest.mark.parametrize("name", ["runmode_x=1", "my_runmode=1", "log_level_x=4"])
def test_035_config_only_touches_the_exact_keys(name):
    assert render_nps_conf(f"{name}\n", {}, "0.35.6") == f"{name}\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Version: 0.34.7\nCore version: 0.34.0", (0, 34, 7)),
        ("Core version: 0.35.0\nVersion: 0.34.7", (0, 34, 7)),
        ("nps built with go1.22.3\nVersion: 0.34.7", (0, 34, 7)),
        ("go1.22.3 only", (1, 22, 3)),
        ("v0.35.6", (0, 35, 6)),
        ("0.35", (0, 35, 0)),
        ("not installed", None),
    ],
)
def test_the_version_line_wins_over_other_numbers(text, expected):
    assert version_tuple(text) == expected


def test_generation_helper():
    assert is_new_generation("0.35")  # a short version still counts
    assert is_new_generation("v0.35.0") and is_new_generation("0.36.1")
    assert not is_new_generation("0.34.10")
    assert not is_new_generation(None) and not is_new_generation("")


# --- #88: defaults and the upgrade-order guard ------------------------------


def test_defaults_keep_npc_connectable_to_both_generations():
    assert is_new_generation(DEFAULT_NPS_VERSION)
    assert not is_new_generation(DEFAULT_NPC_VERSION)


class GuardCluster:
    edge_names = ["old-edge", "new-edge"]
    npc_client_names = ["gw"]

    def __init__(self, edges):
        self._edges = edges

    def get_edge(self, name):
        return SimpleNamespace(ssh_host=f"{name}.invalid")

    def get_npc_client(self, name):
        return SimpleNamespace(
            ssh_host="gw.invalid",
            ssh_user="",
            edges=self._edges,
            conn_type="tls",
            http_proxy="",
            remark="gw",
        )

    def get_vkey_for_npc(self, _cfg):
        return "KEY"

    def get_server_addrs_for_npc(self, _cfg):
        return "a:1,b:2"


def _guard_args(**over):
    values = dict(
        config="x",
        client=None,
        version="v0.35.6",
        release_url=None,
        yes=True,
        verbose=False,
        force_reinstall=False,
        subcommand="install",
        skip_edge_check=False,
    )
    values.update(over)
    return argparse.Namespace(**values)


@pytest.fixture
def guard(monkeypatch):
    installs: list[str] = []
    versions = {"old-edge.invalid": "0.34.7", "new-edge.invalid": "0.35.6"}

    def reader(ssh_host, binary, ssh_user=""):
        return versions[ssh_host]

    def fake_install(**kwargs):
        installs.append(kwargs["version"])
        return SimpleNamespace(success=True, stdout="", stderr="", message="")

    monkeypatch.setattr(cmd_npc, "read_remote_version", reader)
    monkeypatch.setattr(cmd_npc, "install_npc", fake_install)
    return installs, monkeypatch


def test_npc_035_is_refused_while_an_edge_is_on_034(guard, capsys):
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["old-edge", "new-edge"]))

    assert cmd_npc.cmd_npc_install(_guard_args()) == 1

    assert installs == []
    assert "old-edge (0.34.7)" in capsys.readouterr().out


def test_npc_035_installs_once_every_edge_is_new(guard):
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["new-edge"]))

    assert cmd_npc.cmd_npc_install(_guard_args()) == 0
    assert installs == ["v0.35.6"]


def test_skip_edge_check_overrides_the_guard(guard):
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["old-edge"]))

    assert cmd_npc.cmd_npc_install(_guard_args(skip_edge_check=True)) == 0
    assert installs == ["v0.35.6"]


def test_npc_034_is_never_blocked(guard):
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["old-edge"]))

    assert cmd_npc.cmd_npc_install(_guard_args(version="v0.34.7")) == 0
    assert installs == ["v0.34.7"]


def test_unreadable_edge_version_fails_closed(guard):
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["new-edge"]))

    def broken(*_a, **_k):
        raise RuntimeError("ssh down")

    mp.setattr(cmd_npc, "read_remote_version", broken)

    assert cmd_npc.cmd_npc_install(_guard_args()) == 1
    assert installs == []


# --- #89: -launch for NPC 0.35, old flags for 0.34 --------------------------


def _run_install_args(tmp_path, npc_version):
    legacy, launch = npc_install_args("a:1,b:2", "K EY/1", True)
    fake = tmp_path / "npc"
    reply = f'echo "Version: {npc_version}"' if npc_version else ":"
    fake.write_text(
        f'#!/bin/bash\nif [ "$1" = "-version" ]; then {reply}; exit 0; fi\n'
        'for a in "$@"; do echo "[$a]"; done\n'
    )
    fake.chmod(0o755)
    script = (
        f"NPCBIN={fake}\n{_npc_args_shell('$NPCBIN', legacy, launch)}\n"
        "eval $NPCBIN install $NPC_ARGS\n"
    )
    out = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True, check=True
    ).stdout
    return [line for line in out.splitlines() if line.startswith("[")]


def test_npc_034_gets_the_same_arguments_as_before(tmp_path):
    assert _run_install_args(tmp_path, "0.34.7") == [
        "[install]",
        "[-server=a:1,b:2]",
        "[-vkey=K EY/1]",
        "[-tls_enable=true]",
    ]


def test_npc_035_gets_one_launch_link_per_server(tmp_path):
    assert _run_install_args(tmp_path, "0.35.6") == [
        "[install]",
        "[-launch=npc://K%20EY%2F1@a:1?type=tls#connection-1]",
        "[-launch=npc://K%20EY%2F1@b:2?type=tls#connection-2]",
    ]


@pytest.mark.parametrize("reported", ["", "garbage"])
def test_unknown_npc_version_falls_back_to_old_arguments(tmp_path, reported):
    assert _run_install_args(tmp_path, reported)[1].startswith("[-server=")


def test_plain_tcp_uses_the_tcp_carrier():
    _, launch = npc_install_args("a:1", "K", False)
    assert launch == '-launch="npc://K@a:1?type=tcp#connection-1"'
    legacy, _ = npc_install_args("a:1", "K", False)
    assert "-tls_enable" not in legacy


# --- #91: removed tunnel types ----------------------------------------------


class TypedNPS:
    def __init__(self, new_generation):
        self.is_new_generation = new_generation
        self.base_url = "https://edge.invalid"


@pytest.mark.parametrize(
    ("tunnel_type", "new", "expected"),
    [
        ("p2p", False, "p2p"),
        ("file", False, "file"),
        ("p2p", True, "secret"),
        ("tcp", True, "tcp"),
        ("secret", True, "secret"),
        ("socks5", False, "socks5"),
    ],
)
def test_tunnel_type_adapts_only_where_it_was_removed(tunnel_type, new, expected):
    assert tunnel.adapt_tunnel_type(TypedNPS(new), tunnel_type) == expected


def test_file_tunnel_on_035_is_a_clear_error():
    with pytest.raises(NPSAPIError, match="cannot be created on NPS 0.35"):
        tunnel.adapt_tunnel_type(TypedNPS(True), "file")


def test_add_tunnel_sends_the_adapted_type(monkeypatch):
    sent = {}

    class Recorder(TypedNPS):
        is_modern = False

        def request(self, endpoint, method="GET", data=None):
            sent.update(data or {})
            return {"status": 1}

    tunnel.add_tunnel(Recorder(True), client_id=1, tunnel_type="p2p", port=9)

    assert sent["type"] == "secret"


# --- generation detection ----------------------------------------------------


class _Probe(BaseHTTPRequestHandler):
    new = False

    def do_GET(self):  # noqa: N802
        if self.path == "/api/v1/auth/gettime" and self.server.new:
            body = b'{"time": 1700000000}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def log_message(self, *_args):
        pass


@pytest.mark.parametrize(("new", "expected"), [(True, True), (False, False)])
def test_generation_probe(new, expected):
    server = HTTPServer(("127.0.0.1", 0), _Probe)
    server.new = new
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        nps = NPSClient(f"http://127.0.0.1:{server.server_port}", "k")
        assert nps.is_new_generation is expected
    finally:
        server.shutdown()
        server.server_close()


def test_unreachable_server_counts_as_old_but_is_not_remembered():
    nps = NPSClient("http://127.0.0.1:9", "k", timeout=1)

    assert nps.is_new_generation is False
    assert nps._new_generation is None  # probed again next time


def test_a_404_is_a_definite_answer_and_is_remembered():
    server = HTTPServer(("127.0.0.1", 0), _Probe)
    server.new = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        nps = NPSClient(f"http://127.0.0.1:{server.server_port}", "k")
        assert nps.is_new_generation is False
        assert nps._new_generation is False
    finally:
        server.shutdown()
        server.server_close()


def test_upgrade_does_not_uninstall_before_the_download(guard):
    """A failed download must leave the existing NPC in place."""
    installs, mp = guard
    mp.setattr(cmd_npc, "NPSCluster", lambda _c: GuardCluster(["new-edge"]))
    uninstalls: list[str] = []
    mp.setattr(cmd_npc, "uninstall_npc", lambda **kw: uninstalls.append(kw["ssh_host"]))

    args = _guard_args(force_reinstall=True, subcommand="upgrade")
    assert cmd_npc.cmd_npc_install(args) == 0
    assert installs == ["v0.35.6"]
    assert uninstalls == []
