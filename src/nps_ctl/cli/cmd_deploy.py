"""CLI commands: install, uninstall - Deploy NPS to edge nodes."""

import argparse
import sys
from pathlib import Path

from ..cluster import NPSCluster
from ..deploy import (
    DEFAULT_NPS_VERSION,
    install_nps,
    load_template,
    reconfig_nps,
    render_nps_conf,
    uninstall_nps,
    upgrade_nps,
)
from ..updates import read_remote_version
from .helpers import get_template_path


def cmd_install(args: argparse.Namespace) -> int:
    """Install NPS on edge nodes via SSH."""
    import tomllib

    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Load full config to get web credentials and auth_crypt_key
    config_path = Path(args.config)
    with open(config_path, "rb") as f:
        full_config = tomllib.load(f)

    web_config = full_config.get("web", {})
    web_username = web_config.get("username", "admin")
    web_password = web_config.get("password", "")
    auth_crypt_key = full_config.get("auth_crypt_key", "")
    public_vkey = full_config.get("public_vkey", "")

    # Port configuration with defaults
    ports_config = full_config.get("ports", {})
    http_proxy_port = ports_config.get("http_proxy", 30080)
    bridge_tcp_port = ports_config.get("bridge_tcp", ports_config.get("bridge", 51234))
    bridge_tls_port = ports_config.get("bridge_tls", 51235)
    web_port = ports_config.get("web", 25412)

    # Load template
    template_path = args.template
    if template_path:
        template_path = Path(template_path)
    else:
        template_path = get_template_path() / "nps.conf.template"

    try:
        template = load_template(template_path)
    except FileNotFoundError:
        print(f"Warning: Template not found at {template_path}, using default")
        template = None

    # Determine target edges
    if args.edge:
        if args.edge not in cluster.edge_names:
            print(f"Error: Edge '{args.edge}' not found", file=sys.stderr)
            return 1
        target_edges = [args.edge]
    else:
        target_edges = cluster.edge_names

    # Get version
    version = args.version or DEFAULT_NPS_VERSION

    # Confirm
    if not args.yes:
        print(f"Will install NPS {version} on: {', '.join(target_edges)}")
        print("This will:")
        print("  - Download NPS from mirrors (jsdelivr CDN, GitHub)")
        print("  - Install to /etc/nps/ using nps install")
        print("  - Configure and start NPS")
        response = input("Continue? [y/N] ")
        if response.lower() != "y":
            print("Aborted.")
            return 0

    success_count = 0
    fail_count = 0

    for edge_name in target_edges:
        edge = cluster.get_edge(edge_name)
        if not edge or not edge.ssh_host:
            print(f"✗ {edge_name}: No SSH host configured")
            fail_count += 1
            continue

        print(f"\nInstalling NPS on {edge_name} ({edge.ssh_host})...")

        # Generate config for this edge
        variables = {
            "web_username": web_username,
            "web_password": web_password,
            "auth_key": edge.auth_key,
            "auth_crypt_key": auth_crypt_key,
            "public_vkey": public_vkey,
            "http_proxy_port": http_proxy_port,
            "bridge_tcp_port": bridge_tcp_port,
            "bridge_tls_port": bridge_tls_port,
            "web_port": web_port,
        }

        nps_conf = render_nps_conf(
            template or _get_default_template(),
            variables,
            version,
            ports_config.get("mix"),
        )

        result = install_nps(
            ssh_host=edge.ssh_host,
            nps_conf=nps_conf,
            version=args.version or DEFAULT_NPS_VERSION,
            release_url=args.release_url,
        )

        if result.success:
            print(f"✓ {edge_name}: Installed successfully")
            if args.verbose and result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            success_count += 1
        else:
            print(f"✗ {edge_name}: {result.message}")
            if result.stderr:
                for line in result.stderr.strip().split("\n"):
                    print(f"  {line}")
            if result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            fail_count += 1

    print(f"\nSummary: {success_count} succeeded, {fail_count} failed")
    return 0 if fail_count == 0 else 1


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Upgrade NPS binary on edge nodes, preserving all data.

    Downloads a new NPS binary and replaces the existing one in-place.
    Data files (clients.json, hosts.json, tasks.json) are backed up
    before the upgrade and verified afterwards. Configuration is
    regenerated from the current edges.toml.
    """
    import tomllib

    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Determine target edges
    if args.edge:
        if args.edge not in cluster.edge_names:
            print(f"Error: Edge '{args.edge}' not found", file=sys.stderr)
            return 1
        target_edges = [args.edge]
    else:
        target_edges = cluster.edge_names

    version = args.version or DEFAULT_NPS_VERSION

    # Load cluster config for generating nps.conf
    config_path = Path(args.config).expanduser()
    with open(config_path, "rb") as f:
        config = tomllib.load(f)

    auth_crypt_key = config.get("auth_crypt_key", "")
    public_vkey = config.get("public_vkey", "")
    web_username = config.get("web", {}).get("username", "admin")
    web_password = config.get("web", {}).get("password", "admin")
    ports = config.get("ports", {})
    http_proxy_port = ports.get("http_proxy", 30080)
    bridge_tcp_port = ports.get("bridge_tcp", 51234)
    bridge_tls_port = ports.get("bridge_tls", 51235)
    web_port = ports.get("web", 25412)

    # Load template
    template = None
    template_path = args.template
    if template_path:
        template_path = Path(template_path)
    else:
        template_path = get_template_path() / "nps.conf.template"

    try:
        template = load_template(template_path)
    except FileNotFoundError:
        pass

    # Confirm
    if not args.yes:
        print(f"Will upgrade NPS to {version} on: {', '.join(target_edges)}")
        print("This will:")
        print("  - Back up data files (clients, hosts, tunnels)")
        print("  - Download and replace NPS binary only")
        print("  - Update nps.conf from current config")
        print("  - Verify data files and restart NPS")
        response = input("Continue? [y/N] ")
        if response.lower() != "y":
            print("Aborted.")
            return 0

    success_count = 0
    fail_count = 0

    for edge_name in target_edges:
        edge = cluster.get_edge(edge_name)
        if not edge or not edge.ssh_host:
            print(f"✗ {edge_name}: No SSH host configured")
            fail_count += 1
            continue

        print(f"\nUpgrading NPS on {edge_name} ({edge.ssh_host})...")

        # Generate config for this edge
        variables = {
            "web_username": web_username,
            "web_password": web_password,
            "auth_key": edge.auth_key,
            "auth_crypt_key": auth_crypt_key,
            "public_vkey": public_vkey,
            "http_proxy_port": http_proxy_port,
            "bridge_tcp_port": bridge_tcp_port,
            "bridge_tls_port": bridge_tls_port,
            "web_port": web_port,
        }

        nps_conf = render_nps_conf(
            template or _get_default_template(),
            variables,
            version,
            ports.get("mix"),
        )

        result = upgrade_nps(
            ssh_host=edge.ssh_host,
            nps_conf=nps_conf,
            version=version,
            release_url=getattr(args, "release_url", None),
        )

        if result.success:
            print(f"✓ {edge_name}: Upgraded successfully")
            if args.verbose and result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            success_count += 1
        else:
            print(f"✗ {edge_name}: {result.message}")
            if result.stderr:
                for line in result.stderr.strip().split("\n"):
                    print(f"  {line}")
            if result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            fail_count += 1

    print(f"\nSummary: {success_count} succeeded, {fail_count} failed")
    return 0 if fail_count == 0 else 1


def cmd_reconfig(args: argparse.Namespace) -> int:
    """Reconfigure NPS with updated config (no binary download)."""
    import tomllib

    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Load full config
    config_path = Path(args.config)
    with open(config_path, "rb") as f:
        full_config = tomllib.load(f)

    web_config = full_config.get("web", {})
    web_username = web_config.get("username", "admin")
    web_password = web_config.get("password", "")
    auth_crypt_key = full_config.get("auth_crypt_key", "")
    public_vkey = full_config.get("public_vkey", "")

    ports_config = full_config.get("ports", {})
    http_proxy_port = ports_config.get("http_proxy", 30080)
    bridge_tcp_port = ports_config.get("bridge_tcp", ports_config.get("bridge", 51234))
    bridge_tls_port = ports_config.get("bridge_tls", 51235)
    web_port = ports_config.get("web", 25412)

    # Load template
    template_path = args.template
    if template_path:
        template_path = Path(template_path)
    else:
        template_path = get_template_path() / "nps.conf.template"

    try:
        template = load_template(template_path)
    except FileNotFoundError:
        print(f"Warning: Template not found at {template_path}, using default")
        template = None

    # Determine target edges
    if args.edge:
        if args.edge not in cluster.edge_names:
            print(f"Error: Edge '{args.edge}' not found", file=sys.stderr)
            return 1
        target_edges = [args.edge]
    else:
        target_edges = cluster.edge_names

    # Confirm
    if not args.yes:
        print(f"Will reconfigure NPS on: {', '.join(target_edges)}")
        print("This will (without re-downloading binary):")
        print("  - Write new nps.conf from template")
        print("  - Restart NPS service")
        response = input("Continue? [y/N] ")
        if response.lower() != "y":
            print("Aborted.")
            return 0

    success_count = 0
    fail_count = 0

    for edge_name in target_edges:
        edge = cluster.get_edge(edge_name)
        if not edge or not edge.ssh_host:
            print(f"✗ {edge_name}: No SSH host configured")
            fail_count += 1
            continue

        print(f"\nReconfiguring NPS on {edge_name} ({edge.ssh_host})...")

        # The config differs between NPS 0.34 and 0.35, so render for the
        # version actually installed; an unreadable version keeps the 0.34 form.
        try:
            installed_version = read_remote_version(edge.ssh_host, "nps")
        except RuntimeError as e:
            installed_version = None
            print(f"  Warning: NPS version unknown ({e}); writing the 0.34 form")

        variables = {
            "web_username": web_username,
            "web_password": web_password,
            "auth_key": edge.auth_key,
            "auth_crypt_key": auth_crypt_key,
            "public_vkey": public_vkey,
            "http_proxy_port": http_proxy_port,
            "bridge_tcp_port": bridge_tcp_port,
            "bridge_tls_port": bridge_tls_port,
            "web_port": web_port,
        }

        nps_conf = render_nps_conf(
            template or _get_default_template(),
            variables,
            installed_version,
            ports_config.get("mix"),
        )

        result = reconfig_nps(ssh_host=edge.ssh_host, nps_conf=nps_conf)

        if result.success:
            print(f"✓ {edge_name}: Reconfigured successfully")
            if args.verbose and result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            success_count += 1
        else:
            print(f"✗ {edge_name}: {result.message}")
            if result.stderr:
                for line in result.stderr.strip().split("\n"):
                    print(f"  {line}")
            fail_count += 1

    print(f"\nSummary: {success_count} succeeded, {fail_count} failed")
    return 0 if fail_count == 0 else 1


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Uninstall NPS from edge nodes via SSH."""
    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Determine target edges
    if args.edge:
        if args.edge not in cluster.edge_names:
            print(f"Error: Edge '{args.edge}' not found", file=sys.stderr)
            return 1
        target_edges = [args.edge]
    else:
        target_edges = cluster.edge_names

    # Confirm
    if not args.yes:
        print(f"Will uninstall NPS from: {', '.join(target_edges)}")
        print("This will:")
        print("  - Stop and disable Nps.service")
        print("  - Remove /usr/bin/nps")
        print("  - Remove /etc/nps/")
        response = input("Continue? [y/N] ")
        if response.lower() != "y":
            print("Aborted.")
            return 0

    success_count = 0
    fail_count = 0

    for edge_name in target_edges:
        edge = cluster.get_edge(edge_name)
        if not edge or not edge.ssh_host:
            print(f"✗ {edge_name}: No SSH host configured")
            fail_count += 1
            continue

        print(f"\nUninstalling NPS from {edge_name} ({edge.ssh_host})...")

        result = uninstall_nps(ssh_host=edge.ssh_host)

        if result.success:
            print(f"✓ {edge_name}: Uninstalled successfully")
            if args.verbose and result.stdout:
                for line in result.stdout.strip().split("\n"):
                    print(f"  {line}")
            success_count += 1
        else:
            print(f"✗ {edge_name}: {result.message}")
            if result.stderr:
                for line in result.stderr.strip().split("\n"):
                    print(f"  {line}")
            fail_count += 1

    print(f"\nSummary: {success_count} succeeded, {fail_count} failed")
    return 0 if fail_count == 0 else 1


def _get_default_template() -> str:
    """Get the default NPS configuration template."""
    return """#############################################
# NPS Edge Node Configuration
#############################################

appname=nps
runmode=pro
dns_server=1.1.1.1

#############################################
# HTTP Proxy Settings
#############################################
http_proxy_ip=0.0.0.0
http_proxy_port={http_proxy_port}

http_add_origin_header=true
allow_x_real_ip=true
trusted_proxy_ips=127.0.0.1

#############################################
# Client Connection Settings
#############################################
bridge_ip=0.0.0.0
bridge_tcp_port={bridge_tcp_port}
bridge_tls_port={bridge_tls_port}

public_vkey={public_vkey}
disconnect_timeout=60

#############################################
# Web Management Settings
#############################################
web_username={web_username}
web_password={web_password}
open_captcha=true

web_ip=127.0.0.1
web_port={web_port}
web_open_ssl=false

allow_user_login=false
allow_user_register=false
allow_user_change_username=false

#############################################
# API Security Settings
#############################################
auth_key={auth_key}
auth_crypt_key={auth_crypt_key}

#############################################
# Extended Features
#############################################
flow_store_interval=1
allow_flow_limit=true
allow_rate_limit=true
allow_time_limit=true
allow_tunnel_num_limit=true
allow_local_proxy=false
allow_connection_num_limit=true
allow_multi_ip=true
system_info_display=true

#############################################
# Logging
#############################################
log_level=4
log_path=/var/log/nps.log
log_max_files=10
log_max_days=7
log_max_size=2
"""
