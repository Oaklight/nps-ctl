"""CLI commands: edge check-update, client check-update."""

import argparse

from rich.markup import escape

from ..cluster import NPSCluster
from ..updates import UpdateRow, check_targets, fetch_latest_version
from .helpers import (
    console,
    create_table,
    print_error,
    print_json,
    validate_read_target,
)

_STATE_CELL = {
    "current": "[green]Up to date[/green]",
    "update": "[yellow]Update available[/yellow]",
    "ahead": "[cyan]Newer than release[/cyan]",
    "unknown": "[yellow]Unknown[/yellow]",
    "error": "[red]Error[/red]",
}


def _report(
    args: argparse.Namespace,
    kind: str,
    title: str,
    latest: str,
    rows: list[UpdateRow],
) -> int:
    """Print the update report and return the exit code."""
    outdated = sum(row.state == "update" for row in rows)
    failed = sum(row.state in ("error", "unknown") for row in rows)

    if getattr(args, "json", False):
        print_json(
            {
                "latest": latest,
                kind: [row.to_dict() for row in rows],
                "summary": {
                    "total": len(rows),
                    "outdated": outdated,
                    "failed": failed,
                },
            }
        )
    else:
        table = create_table(title=f"{title} (latest {latest})")
        table.add_column(kind[:-1].capitalize(), style="bold")
        table.add_column("SSH Host")
        table.add_column("Installed")
        table.add_column("State")
        for row in rows:
            state = _STATE_CELL[row.state]
            if row.error:
                state += f" [dim]{escape(row.error)}[/dim]"
            table.add_row(row.name, row.ssh_host or "-", row.installed or "-", state)
        console.print(table, crop=False)
        console.print(
            f"[dim]{len(rows)} checked, {outdated} outdated, {failed} failed[/dim]"
        )

    if failed:
        return 1
    if outdated and getattr(args, "strict", False):
        return 1
    return 0


def _latest(args: argparse.Namespace) -> str | None:
    """Resolve the latest release tag, honouring --latest."""
    override = getattr(args, "latest", None)
    if override:
        return override
    try:
        return fetch_latest_version()
    except RuntimeError as e:
        if getattr(args, "json", False):
            print_json({"error": str(e)})
        else:
            print_error(str(e))
        return None


def cmd_edge_check_update(args: argparse.Namespace) -> int:
    """Compare the NPS version on each edge with the latest release."""
    error = validate_read_target(args)
    if error:
        print_error(error)
        return 2
    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print_error(str(e))
        return 1

    if args.edge:
        if args.edge not in cluster.edge_names:
            print_error(f"Edge '{args.edge}' not found")
            return 1
        names = [args.edge]
    else:
        names = cluster.edge_names

    latest = _latest(args)
    if latest is None:
        return 1

    targets = []
    for name in names:
        edge = cluster.get_edge(name)
        targets.append((name, edge.ssh_host if edge else "", ""))
    rows = check_targets(targets, "nps", latest)
    return _report(args, "edges", "NPS Edge Versions", latest, rows)


def cmd_client_check_update(args: argparse.Namespace) -> int:
    """Compare the NPC version on each client machine with the latest release."""
    try:
        cluster = NPSCluster(args.config)
    except FileNotFoundError as e:
        print_error(str(e))
        return 1

    if args.client:
        if args.client not in cluster.npc_client_names:
            print_error(f"NPC client '{args.client}' not found")
            return 1
        names = [args.client]
    else:
        names = cluster.npc_client_names
    if not names:
        print_error("No NPC clients configured")
        return 1

    latest = _latest(args)
    if latest is None:
        return 1

    targets = []
    for name in names:
        npc = cluster.get_npc_client(name)
        targets.append((name, npc.ssh_host if npc else "", npc.ssh_user if npc else ""))
    rows = check_targets(targets, "npc", latest)
    return _report(args, "clients", "NPC Client Versions", latest, rows)
