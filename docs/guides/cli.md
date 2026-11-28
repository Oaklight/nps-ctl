# CLI Reference

nps-ctl provides a rich command-line interface organized into five command groups. Each group manages a different aspect of your NPS infrastructure. For a quick overview of all flags, see the [CLI Quick Reference](../reference/cli-flags.md).

## Global Options

| Option | Description |
| --- | --- |
| `--config PATH` | Path to `edges.toml` config file |
| `--debug` | Enable debug logging |
| `-v`, `--verbose` | Enable verbose output |
| `--proxy URL` | HTTP proxy URL |
| `--socks-proxy URL` | SOCKS5 proxy URL |
| `--auto-proxy HOST` | Auto-create SSH SOCKS proxy via specified host |
| `--no-ssl-verify` | Disable SSL certificate verification |
| `--json` | Emit machine-readable JSON (list, status, and `edge list`) |
| `--no-color` | Disable colored output |
| `-V`, `--version` | Show version and exit |

Read commands (`client list`, `edge status`, `host list`, `host status`,
`tunnel list`, `tunnel status`) default to **all** configured edges;
`-e/--edge` narrows to one edge and `-a/--all` is an explicit all-edges
alias. Mutating commands (`client del`, `host/tunnel add|del|edit`) require
one of `-e` or `-a`; there is no silent cluster-wide default.

## Command Groups

nps-ctl organizes commands into five groups: `client`, `edge`, `tunnel`, `host`, and `util`.

---

## `client` — NPC Client Management

### `client list`

List clients from NPS API and optionally update `clients.toml`.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query clients from (default: all edges) |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |
| `--update` | Update `clients.toml` with fetched client info |
| `--dry-run` | Show what would be written without modifying `clients.toml` |

```bash
nps-ctl client list                   # All edges
nps-ctl client list -e nps-us         # Specific edge
nps-ctl client list -a                # All edges (explicit)
nps-ctl client list --json            # Machine-readable output
nps-ctl client list -e nps-us --update  # Fetch and update clients.toml
```

### `client push`

Push client configs from `clients.toml` to edges.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Specific client name to push (default: all clients) |
| `-e`, `--edge` EDGE | Specific edge to push to (default: all edges in client config) |
| `--dry-run` | Show what would be pushed without making changes |
| `--update` | Update existing clients on edges (sync vkey from `clients.toml`) |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl client push                         # Push all clients to all edges
nps-ctl client push -c my-server            # Push specific client
nps-ctl client push -e nps-us --update      # Update existing clients on one edge
nps-ctl client push --dry-run               # Preview changes
```

### `client add`

Interactively add a new client entry to `clients.toml`.

| Option | Description |
| --- | --- |
| `--name` | Client name (skip interactive prompt) |
| `--ssh-host` | SSH host (skip interactive prompt) |
| `--edges` EDGE [EDGE ...] | Edge names (skip interactive prompt) |
| `--vkey` | Verify key (auto-generated if not provided) |
| `--conn-type` {tls,tcp,kcp} | Connection type (default: tls) |
| `--push` | After writing `clients.toml`, push just the new client to its configured edges |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl client add                                        # Fully interactive
nps-ctl client add --name my-server --ssh-host 10.0.0.5   # Partially pre-filled
nps-ctl client add --name my-server --ssh-host 10.0.0.5 \
  --edges nps-asia --push -y                              # Create and push in one step
```

Without `--push` the command only writes `clients.toml` and prints the
`client push -c NAME` follow-up. With `--push`, the client is matched on the
edges by verify key (remark is the fallback), and the command exits 1 if any
edge push fails.

### `client del`

Delete a client from edge(s). Requires one of `--id` or `-r/--remark` (mutually exclusive).

| Option | Description |
| --- | --- |
| `--id` ID | Client ID (edge-specific, requires `-e`) |
| `-r`, `--remark` NAME | Client remark name (can operate across all edges) |
| `-e`, `--edge` EDGE | Edge name (required for `--id`; required for `--remark` unless `-a/--all`) |
| `-a`, `--all` | Delete the named client from every configured edge |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl client del --id 3 -e nps-us -y          # Delete by edge-specific ID
nps-ctl client del -r my-server -a               # Delete by remark across all edges
```

### `client install`

Install NPC on client machines via SSH.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to install (default: all clients) |
| `--version` VER | NPC version to install |
| `--release-url` URL | Custom release URL for NPC binary |
| `--skip-edge-check` | Install NPC 0.35+ even when an edge is older than NPS 0.35 (that client will not connect to the edge) |
| `--force-reinstall` | *(Deprecated: use `client upgrade`)* Force reinstall |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl client install                          # Install all clients
nps-ctl client install -c my-server             # Install specific client
nps-ctl client install --version v0.34.7 -y     # Specific version, no prompt
```

### `client check-update`

Compare the NPC version on each client machine with the latest upstream release. Read-only, same behaviour and exit codes as `edge check-update`.

| Option | Description |
| --- | --- |
| `-c`, `--client` CLIENT | Client name to check (default: all clients) |
| `--latest` VER | Compare against this version instead of querying GitHub |
| `--strict` | Exit 1 when an update is available |
| `--json` | Emit machine-readable JSON |

```bash
nps-ctl client check-update
```

### `client upgrade`

Upgrade NPC binary and reconfigure on client machines.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to upgrade (default: all clients) |
| `--version` VER | NPC version to install |
| `--release-url` URL | Custom release URL for NPC binary |
| `--skip-edge-check` | Install NPC 0.35+ even when an edge is older than NPS 0.35 (that client will not connect to the edge) |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

!!! note "NPC 0.35 and NPS 0.34"
    NPC 0.35 only speaks the new protocol and cannot connect to NPS 0.34, so upgrade every edge first. When the target NPC version is 0.35 or later, nps-ctl reads the NPS version on each of the client's edges and refuses the install if one is older or unreadable (`--skip-edge-check` overrides). The default NPC version stays `v0.34.7`, which connects to both generations. NPC 0.35 is installed with `-launch` links; 0.34 keeps `-server/-vkey/-tls_enable`. The choice is made on the client from the binary's own version.

```bash
nps-ctl client upgrade                           # Upgrade all clients
nps-ctl client upgrade -c my-server -v           # Upgrade one client, verbose
```

### `client reconfig`

Reconfigure NPC with updated server addresses (no binary download).

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to reconfigure (default: all clients) |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl client reconfig                          # Reconfigure all clients
nps-ctl client reconfig -c my-server             # Reconfigure specific client
```

### `client uninstall`

Uninstall NPC from client machines via SSH.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to uninstall (default: all clients) |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl client uninstall -c my-server -y
```

### `client status`

Check NPC status on client machines.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to check (default: all clients) |
| `--parallel` | Check all clients in parallel via SSH |

```bash
nps-ctl client status                            # Check all clients
nps-ctl client status -c my-server               # Check specific client
nps-ctl client status --parallel                 # Parallel check
```

The final line reports `ok: N, failed: N`. The command exits 1 if any SSH
check fails or any client's NPC is not installed and running; a running
service exits 0.

### `client restart`

Restart NPC service on client machines.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name to restart (default: all clients) |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl client restart
nps-ctl client restart -c my-server
```

---

## `edge` — NPS Edge Node Management

### `edge list`

List every edge configured in `edges.toml` without network access.

| Option | Description |
| --- | --- |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl edge list
nps-ctl edge list --json
```

### `edge status`

Show reachability and inventory for all or selected edges. This fetches the
full client, host, and tunnel lists, so its cost grows with the cluster: it
is an inventory command, not a lightweight health probe. On legacy API edges,
listing tunnels requires one request per tunnel type (eight total); the modern
API uses a single request. The eighth mode, `mixProxy`, is how djylb/nps
stores socks5 and httpProxy tunnels, so without it those tunnels would be
missing from every count.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query (default: all edges) |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl edge status
nps-ctl edge status -e nps-us
nps-ctl edge status -a --json
```

Columns are `Edge`, `Region`, `API URL`, `Status`, `Clients`, `Hosts`, and
`Tunnels`. `Clients` is `<online>/<total>`; `Hosts` is `<count> (<n> ports)`
and `Tunnels` is `<count> (<n> running, <n> ports)`. Ports are distinct:
host ports come from `Target.TargetStr`, tunnel ports from `Port`/`Ports`.
A count that could not be fetched is shown as `-`.

Status values:

- `✓ Online` — all requested fetches succeeded.
- `⚠ Partial` — at least one requested fetch succeeded, but not all.
- `✗ Offline` — every requested fetch failed.

The summary line reports online edges and adds `N partial` when any selected
edge returned a partial result, followed by client, host, and tunnel totals.

JSON keeps `summary: {configured, online, offline}` and adds per-edge `ok`,
`partial`, `clients_ok`, `clients_total`, `clients_online`, `hosts_ok`,
`hosts_total`, `ports`, `tunnels_ok`, `tunnels_total`, `tunnels_running`,
`tunnel_ports`, and `error`, plus a top-level `totals`. Unrequested resources
and failed counts are `null`, never `0`.

Exits 1 if any edge is offline, or if any client, host, or tunnel fetch failed.

### `edge install`

Install NPS on edge nodes via SSH.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to install (default: all edges) |
| `--template` PATH | Path to NPS config template |
| `--version` VER | NPS version to install |
| `--release-url` URL | Custom release URL for NPS binary |
| `--force-reinstall` | *(Deprecated: use `edge upgrade`)* Force reinstall |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl edge install -e nps-us -y
nps-ctl edge install --version v0.34.7
```

### `edge upgrade`

Upgrade NPS binary on edge nodes (preserves data files). The default version is `v0.35.6`. `nps.conf` is rendered for the target version: NPS 0.34 gets the template as written; NPS 0.35 gets a named `log_level` (`4` becomes `warn`) and no `runmode`. `edge reconfig` reads the installed version from each edge and renders to match.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to upgrade (default: all edges) |
| `--template` PATH | Path to NPS config template |
| `--version` VER | NPS version to install |
| `--release-url` URL | Custom release URL for NPS binary |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl edge upgrade -e nps-us -v
nps-ctl edge upgrade --version v0.34.7 -y
```

### `edge check-update`

Compare the NPS version on each edge with the latest upstream release. Read-only: the version is read over SSH and nothing is installed. Exits 1 when an edge cannot be checked, or, with `--strict`, when an update is available.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to check (default: all edges) |
| `-a`, `--all` | Check every configured edge |
| `--latest` VER | Compare against this version instead of querying GitHub |
| `--strict` | Exit 1 when an update is available |
| `--json` | Emit machine-readable JSON |

```bash
nps-ctl edge check-update
nps-ctl edge check-update --strict --json
```

### `edge reconfig`

Reconfigure NPS with updated config (no binary download). Restarts the service.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to reconfigure (default: all edges) |
| `--template` PATH | Path to NPS config template |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl edge reconfig -e nps-us
```

### `edge uninstall`

Uninstall NPS from edge nodes via SSH.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to uninstall (default: all edges) |
| `-y`, `--yes` | Skip confirmation prompts |
| `-v`, `--verbose` | Show detailed output |

```bash
nps-ctl edge uninstall -e nps-us -y
```

### `edge primary`

Show or set the primary edge. The primary is the default source for
`edge sync` and is shown with a badge in the web dashboard.

| Option | Description |
| --- | --- |
| `NAME` | Edge to set as primary (omit to show the current one) |
| `--json` (global) | Print `{"primary": ..., "valid": ...}` |

```bash
nps-ctl edge primary                # show
nps-ctl edge primary nps-asia       # set (must be a configured edge)
```

The edit is a comment-preserving, atomic write to `edges.toml`.

### `edge add`

Append a new `[[edges]]` entry to `edges.toml` without editing it by hand.

| Option | Description |
| --- | --- |
| `NAME` | New edge name (must not already exist) |
| `--api-url` URL | Edge API URL (`http` or `https`, required) |
| `--region` TEXT | Display region |
| `--ssh-host` HOST | SSH host alias for install/upgrade commands |
| `--no-auth-key` | Skip the auth key prompt |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
export NPS_EDGE_AUTH_KEY='...'      # or omit and enter it at the hidden prompt
nps-ctl edge add nps-eu --api-url https://nps-eu.example.com --ssh-host cloud.deu1
```

The key is never read from argv and is not echoed. Comments in `edges.toml`
are preserved, and the edit is re-parsed and verified before it is written.

### `edge sync`

Sync configuration from one edge to others.

| Option | Description |
| --- | --- |
| `-f`, `--from` EDGE | Source edge name (default: the configured primary) |
| `-e`, `--edge`, `--to` EDGE [EDGE ...] | Target edge name(s) to sync to (default: all other edges) |
| `-t`, `--type` {all,clients,tunnels,hosts} | Type of configuration to sync (default: all) |
| `--prune` | Delete resources on targets that are absent from the source |
| `-y`, `--yes` | Skip confirmation prompts |
| `--parallel` | Sync to targets in parallel |
| `-q`, `--quiet` | Suppress detailed output |
| `-w`, `--workers` N | Number of parallel workers |

```bash
nps-ctl edge sync -f nps-asia                        # Sync all to all other edges
nps-ctl edge sync -f nps-asia --to nps-us             # Sync to specific edge
nps-ctl edge sync -f nps-asia -t tunnels --parallel   # Sync only tunnels, parallel
nps-ctl edge sync -y                                  # Sync from the primary
nps-ctl edge sync --prune -y                          # Also delete extras on targets
```

Without `-f` and without a primary, the command exits 2 with a hint. The final
line reports `edges ok: N, failed: N`. The command exits 1 if any target edge
cannot be reached or any synced operation fails.

`--prune` is destructive: it deletes clients, tunnels, and hosts on each
target that are not present on the source (tunnels and hosts before clients).
It requires confirmation unless `-y` is passed, and it aborts before changing
anything if a selected source fetch fails, so an unreachable source can never
be mistaken for an empty one.

### `edge export`

Export edge configuration to a file.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to export (default: first configured edge) |
| `-o`, `--output` PATH | Output file path |

```bash
nps-ctl edge export -e nps-us -o backup.json
nps-ctl edge export                                   # First configured edge
```

---

## `tunnel` — Tunnel Management

### `tunnel status`

Show client liveness and tunnel inventory for selected edges.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query (default: all edges) |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl tunnel status
nps-ctl tunnel status -e nps-us
nps-ctl tunnel status -a --json
```

Columns are `Edge`, `Region`, `Status`, `Clients`, `Tunnels`, `Running`, and
`Ports`. `Clients` is `<online>/<total>`; `Ports` counts distinct server ports
from `Port` and `Ports`, expanding ranges the same way the server's
`common.GetPorts` does (including swapping a reversed range). Auto-assigned
or invalid ports are ignored. All tunnel modes are counted, including
`mixProxy` on djylb/nps. Hosts are not fetched, so host counts are `null` in
JSON.

The command exits 0 only when every selected edge's client and tunnel fetches
succeed, 1 on any fetch or configuration failure (including an unknown `-e`),
and 2 when `-e` and `-a` are combined.

### `tunnel list`

List tunnels on edge nodes.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query (default: all edges) |
| `-t`, `--type` {tcp,udp,socks5,httpProxy,mixProxy,secret,p2p,file} | Filter by tunnel type |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl tunnel list                       # All edges
nps-ctl tunnel list -a                    # All edges (explicit)
nps-ctl tunnel list -e nps-us             # Specific edge
nps-ctl tunnel list -t tcp                # Only TCP tunnels
nps-ctl tunnel list -e nps-us -t udp      # UDP tunnels on specific edge
nps-ctl tunnel list --json                # Machine-readable output
```

`mixProxy` matches both proxy kinds. `socks5` and `httpProxy` also match
`mixProxy` rows, which is how djylb/nps stores those tunnels. The table shows
each row's stored `Mode`, so on djylb/nps a proxy filter prints rows labelled
`mixProxy`; the filter, not the label, identifies the matched proxy kind.

### `tunnel add`

Add a new tunnel to edge nodes.

| Option | Description |
| --- | --- |
| `-c`, `--client` NAME | Client name or ID (required) |
| `-t`, `--type` {tcp,udp,socks5,httpProxy} | Tunnel type (default: tcp) |
| `-p`, `--port` PORT | Server port |
| `-T`, `--target` ADDR | Target address (host:port) |
| `-e`, `--edge` EDGE | Edge name to add tunnel to (required unless `-a/--all`) |
| `-a`, `--all` | Add the tunnel to every configured edge |
| `-r`, `--remark` TEXT | Tunnel remark |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl tunnel add -c my-server -t tcp -p 8080 -T 127.0.0.1:80 -a
nps-ctl tunnel add -c my-server -t udp -p 5353 -T 127.0.0.1:53 -a -r "dns"
nps-ctl tunnel add -c my-server -t socks5 -p 1080 -e nps-us
```

### `tunnel del`

Delete a tunnel from edge node(s). Locate by `--id`, `-r/--remark`, or `-p/--port` + `-t/--type` (cross-edge locators).

| Option | Description |
| --- | --- |
| `--id` ID | Tunnel ID (edge-specific, requires `-e`) — mutually exclusive with `--remark` |
| `-r`, `--remark` TEXT | Tunnel remark (can operate across all edges) — mutually exclusive with `--id` |
| `-p`, `--port` PORT | Server port (use with `-t/--type` to locate tunnel across edges) |
| `-t`, `--type` {tcp,udp,socks5,httpProxy,mixProxy} | Tunnel type (use with `-p/--port` to locate tunnel across edges) |
| `-e`, `--edge` EDGE | Edge name (required with `--id`; otherwise use this or `-a/--all`) |
| `-a`, `--all` | Delete the matching tunnel from every configured edge |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl tunnel del --id 5 -e nps-us -y           # By edge-specific ID
nps-ctl tunnel del -r "dns" -a                    # By remark across all edges
nps-ctl tunnel del -p 8080 -t tcp -a              # By port+type across all edges
```

!!! note "Multi-match safety"
    If multiple tunnels match the locator, the command errors out. Use `--id` with `-e` for precision.

!!! note "Port ranges"
    `-p/--port` matches the tunnel's `Port` or any port in its `Ports` range.

### `tunnel edit`

Edit an existing tunnel on edge node(s). Locator arguments (`--id`, `-r/--remark`, `-p/--port` + `-t/--type`) identify the tunnel; `--new-*` arguments specify the changes.

**Locator options:**

| Option | Description |
| --- | --- |
| `--id` ID | Tunnel ID to edit (edge-specific, requires `-e`) — mutually exclusive with `--remark` |
| `-r`, `--remark` TEXT | Tunnel remark to locate (can operate across all edges) — mutually exclusive with `--id` |
| `-p`, `--port` PORT | Server port to locate (use with `-t/--type` across edges) |
| `-t`, `--type` {tcp,udp,socks5,httpProxy,mixProxy} | Tunnel type to locate (use with `-p/--port` across edges) |
| `-e`, `--edge` EDGE | Edge name (required with `--id`; otherwise use this or `-a/--all`) |
| `-a`, `--all` | Edit the matching tunnel on every configured edge |

**Value options (what to change):**

| Option | Description |
| --- | --- |
| `--new-target` ADDR | New target address (host:port) |
| `--new-port` PORT | New server port |
| `--new-remark` TEXT | New tunnel remark |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl tunnel edit -r "dns" -a --new-target 10.0.0.1:53
nps-ctl tunnel edit -p 8080 -t tcp -a --new-port 9090
nps-ctl tunnel edit --id 5 -e nps-us --new-remark "web-proxy"
```

### `tunnel start`

Start a stopped tunnel on an edge node.

| Option | Description |
| --- | --- |
| `--id` ID | Tunnel ID to start (required) |
| `-e`, `--edge` EDGE | Edge name (required) |

```bash
nps-ctl tunnel start --id 5 -e nps-us
```

### `tunnel stop`

Stop a running tunnel on an edge node.

| Option | Description |
| --- | --- |
| `--id` ID | Tunnel ID to stop (required) |
| `-e`, `--edge` EDGE | Edge name (required) |

```bash
nps-ctl tunnel stop --id 5 -e nps-us
```

---

## `host` — Host Mapping Management

### `host list`

List host mappings on edge nodes.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query (default: all edges) |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--matrix` | Domain-by-edge presence matrix |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl host list
nps-ctl host list -a
nps-ctl host list -e nps-us
nps-ctl host list --matrix          # Presence of every domain on every edge
nps-ctl host list --matrix --json
```

The matrix shows the union of domains as rows and configured edges as
columns. Cells are `✓` present, `-` missing, and `!` fetch failed; failed
edges also show their error under the table. The command exits 1 when any
edge could not be fetched.

### `host status`

Show client liveness and host inventory for selected edges.

| Option | Description |
| --- | --- |
| `-e`, `--edge` EDGE | Edge name to query (default: all edges) |
| `-a`, `--all` | Explicit all-edges alias (the default) |
| `--json` | Emit machine-readable JSON |
| `--no-color` | Disable colored output |

```bash
nps-ctl host status
nps-ctl host status -e nps-us
nps-ctl host status -a --json
```

Columns are `Edge`, `Region`, `Status`, `Clients`, `Hosts`, and `Ports`, with
the same status and count rules as `edge status`. The summary line reports
online edges (plus `N partial` when applicable), online/total clients, host
mappings, and distinct target ports. Error lines are prefixed with `✗`.
Unknown counts render as `-` in tables and `null` in JSON.

The command exits 0 only when every selected edge's client and host fetches
succeed, 1 on any fetch or configuration failure (including an unknown `-e`),
and 2 when `-e` and `-a` are combined.

### `host add`

Add a new host mapping to edge nodes.

| Option | Description |
| --- | --- |
| `-d`, `--domain` DOMAIN | Domain name (required) |
| `-c`, `--client` NAME | Client name or ID (required) |
| `-T`, `--target` ADDR | Target address (host:port) (required) |
| `-e`, `--edge` EDGE | Edge name to add host mapping to (required unless `-a/--all`) |
| `-a`, `--all` | Add the host mapping to every configured edge |
| `-r`, `--remark` TEXT | Host mapping remark |
| `--auth` TEXT | HTTP Basic Auth (`"user=pass"` or `"user1=pass1,user2=pass2"`) |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl host add -d app.example.com -c my-server -T :8080 -a
nps-ctl host add -d api.example.com -c my-server -T 127.0.0.1:3000 -a -r "api"
nps-ctl host add -d private.example.com -c my-server -T :8080 -a --auth "admin=secret"
```

### `host del`

Delete a host mapping from edge node(s). Requires one of `--id`, `-d/--domain`, or `-r/--remark` (mutually exclusive).

| Option | Description |
| --- | --- |
| `--id` ID | Host ID (edge-specific, requires `-e`) |
| `-d`, `--domain` DOMAIN | Host domain name (can operate across all edges) |
| `-r`, `--remark` TEXT | Host remark (can operate across all edges) |
| `-e`, `--edge` EDGE | Edge name (required with `--id`; otherwise use this or `-a/--all`) |
| `-a`, `--all` | Delete the matching host mapping from every configured edge |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl host del --id 2 -e nps-us -y             # By edge-specific ID
nps-ctl host del -d app.example.com -a            # By domain across all edges
nps-ctl host del -r "api" -a                      # By remark across all edges
```

!!! note "Multi-match safety"
    If multiple host mappings match the locator, the command errors out. Use `--id` with `-e` for precision.

### `host edit`

Edit an existing host mapping on edge node(s). Locator arguments identify the host; `--new-*` arguments specify the changes.

**Locator options:**

| Option | Description |
| --- | --- |
| `--id` ID | Host ID to edit (edge-specific, requires `-e`) — mutually exclusive with `--domain` and `--remark` |
| `-d`, `--domain` DOMAIN | Host domain to locate (can operate across all edges) |
| `-r`, `--remark` TEXT | Host remark to locate (can operate across all edges) |
| `-e`, `--edge` EDGE | Edge name (required with `--id`; otherwise use this or `-a/--all`) |
| `-a`, `--all` | Edit the matching host mapping on every configured edge |

**Value options (what to change):**

| Option | Description |
| --- | --- |
| `--new-domain` DOMAIN | New domain name |
| `--new-target` ADDR | New target address (host:port) |
| `--new-remark` TEXT | New host remark |
| `--auth` TEXT | HTTP Basic Auth (`"user=pass"` or empty string to clear) |
| `-y`, `--yes` | Skip confirmation prompts |

```bash
nps-ctl host edit -d app.example.com -a --new-target :9090
nps-ctl host edit -r "api" -a --new-domain api-v2.example.com
nps-ctl host edit --id 2 -e nps-us --new-remark "web-app"
nps-ctl host edit -d private.example.com -a --auth ""   # clear auth
```

---

## `util` — Utility Commands

### `util generate-auth-key`

Generate a random authentication key for NPS.

| Option | Description |
| --- | --- |
| `length` | Key length (positional, default: 43) |

```bash
nps-ctl util generate-auth-key          # Default 43 characters
nps-ctl util generate-auth-key 64       # Custom length
```

---

See also: [CLI Quick Reference](../reference/cli-flags.md) for a compact flag lookup table.
