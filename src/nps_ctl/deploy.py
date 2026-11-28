"""NPS deployment module for installing and uninstalling NPS servers.

This module provides functions for deploying NPS to remote servers via SSH.
"""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

# Default NPS version
DEFAULT_NPS_VERSION = "v0.35.6"

# Default NPC version (same as NPS)
# Kept at 0.34: an NPC 0.35 only speaks the new protocol and cannot connect to
# an NPS 0.34, while an NPC 0.34 still connects to both. Raise it only once
# every edge runs NPS 0.35 (``client install --version`` can still pick 0.35).
DEFAULT_NPC_VERSION = "v0.34.7"

# Mirror sources for NPS releases (in priority order)
# Uses jsdelivr CDN and ghfast.top proxy which are faster in China and other regions
NPS_MIRROR_SOURCES = [
    "https://fastly.jsdelivr.net/gh/djylb/nps-mirror@{version}/linux_{arch}_server.tar.gz",
    "https://cdn.jsdelivr.net/gh/djylb/nps-mirror@{version}/linux_{arch}_server.tar.gz",
    "https://ghfast.top/https://github.com/djylb/nps/releases/download/{version}/linux_{arch}_server.tar.gz",
    "https://github.com/djylb/nps/releases/download/{version}/linux_{arch}_server.tar.gz",
]

# Mirror sources for NPC releases (in priority order)
NPC_MIRROR_SOURCES = [
    "https://fastly.jsdelivr.net/gh/djylb/nps-mirror@{version}/linux_{arch}_client.tar.gz",
    "https://cdn.jsdelivr.net/gh/djylb/nps-mirror@{version}/linux_{arch}_client.tar.gz",
    "https://ghfast.top/https://github.com/djylb/nps/releases/download/{version}/linux_{arch}_client.tar.gz",
    "https://github.com/djylb/nps/releases/download/{version}/linux_{arch}_client.tar.gz",
]

# Default NPS release URL (djylb/nps fork) - kept for backward compatibility
# Note: hardcoded to amd64; prefer get_download_urls() with arch detection
DEFAULT_NPS_RELEASE_URL = (
    f"https://github.com/djylb/nps/releases/download/{DEFAULT_NPS_VERSION}/"
    "linux_amd64_server.tar.gz"
)

# Fallback systemd service template matching upstream's Nps.service.
# Used when `nps install` silently fails to create the service file.
# NPS_BIN is expanded at shell runtime.
_NPS_SERVICE_TEMPLATE = """\
[Unit]
Description=NPS Server
ConditionFileIsExecutable=$NPS_BIN
Requires=network.target
After=network-online.target syslog.target
[Service]
LimitNOFILE=65536
StartLimitInterval=5
StartLimitBurst=10
ExecStart=$NPS_BIN service
Restart=always
RestartSec=120
[Install]
WantedBy=multi-user.target
"""


def _nps_service_fallback_block() -> str:
    """Generate shell script block that creates Nps.service if missing."""
    return f"""\
if [ ! -f /etc/systemd/system/Nps.service ]; then
    echo "Service file missing, creating fallback Nps.service..."
    NPS_BIN=$(command -v nps 2>/dev/null || echo "/usr/bin/nps")
    cat > /etc/systemd/system/Nps.service << EOFSVC
{_NPS_SERVICE_TEMPLATE}EOFSVC
fi"""


@dataclass
class DeployResult:
    """Result of a deployment operation."""

    success: bool
    message: str
    stdout: str = ""
    stderr: str = ""


def _sudo_prefix(ssh_user: str) -> str:
    """Return 'sudo ' for non-root SSH users, empty string otherwise.

    Args:
        ssh_user: SSH login user. Empty string means SSH config default
            (typically root for server hosts).

    Returns:
        'sudo ' if the user is explicitly non-root, '' otherwise.
    """
    if ssh_user and ssh_user != "root":
        return "sudo "
    return ""


def load_template(template_path: Path | str) -> str:
    """Load a template file.

    Args:
        template_path: Path to the template file.

    Returns:
        Template content as string.

    Raises:
        FileNotFoundError: If template file doesn't exist.
    """
    path = Path(template_path)
    if not path.exists():
        raise FileNotFoundError(f"Template file not found: {path}")
    return path.read_text()


def render_template(template: str, variables: dict[str, Any]) -> str:
    """Render a template with variables.

    Uses simple {variable} substitution.

    Args:
        template: Template string with {variable} placeholders.
        variables: Dictionary of variable names to values.

    Returns:
        Rendered template string.
    """
    result = template
    for key, value in variables.items():
        result = result.replace(f"{{{key}}}", str(value))
    return result


def ssh_execute(
    ssh_host: str,
    script: str,
    timeout: int = 120,
    ssh_user: str = "",
) -> DeployResult:
    """Execute a script on a remote host via SSH.

    Args:
        ssh_host: SSH host (e.g., "cloud.deu1").
        script: Bash script to execute.
        timeout: Command timeout in seconds.
        ssh_user: SSH login user (overrides SSH config default).

    Returns:
        DeployResult with success status and output.
    """
    try:
        ssh_cmd = ["ssh"]
        if ssh_user:
            ssh_cmd.extend(["-l", ssh_user])
        ssh_cmd.extend([ssh_host, "bash -s"])
        result = subprocess.run(
            ssh_cmd,
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

        if result.returncode == 0:
            return DeployResult(
                success=True,
                message="Command executed successfully",
                stdout=result.stdout,
                stderr=result.stderr,
            )
        else:
            return DeployResult(
                success=False,
                message=f"Command failed with exit code {result.returncode}",
                stdout=result.stdout,
                stderr=result.stderr,
            )

    except subprocess.TimeoutExpired:
        return DeployResult(
            success=False,
            message="SSH command timed out",
        )
    except Exception as e:
        return DeployResult(
            success=False,
            message=f"SSH error: {e}",
        )


def get_download_urls(
    version: str = DEFAULT_NPS_VERSION, arch: str = "amd64"
) -> list[str]:
    """Get list of download URLs for NPS release.

    Args:
        version: NPS version tag (e.g., "v0.34.1").
        arch: Target architecture (e.g., "amd64", "arm64", "arm", or
            "${ARCH}" for shell-side expansion).

    Returns:
        List of URLs to try in order.
    """
    return [url.format(version=version, arch=arch) for url in NPS_MIRROR_SOURCES]


def get_npc_download_urls(
    version: str = DEFAULT_NPC_VERSION, arch: str = "amd64"
) -> list[str]:
    """Get list of download URLs for NPC release.

    Args:
        version: NPC version tag (e.g., "v0.34.1").
        arch: Target architecture (e.g., "amd64", "arm64", "arm", or
            "${ARCH}" for shell-side expansion).

    Returns:
        List of URLs to try in order.
    """
    return [url.format(version=version, arch=arch) for url in NPC_MIRROR_SOURCES]


# First NPS/NPC release with the new protocol, config keys and API.
NEW_GENERATION = (0, 35, 0)

# Old numeric log levels (0 emergency .. 7 debug) to the 0.35 level names.
_LEGACY_LOG_LEVELS = {
    "0": "error",
    "1": "error",
    "2": "error",
    "3": "error",
    "4": "warn",
    "5": "info",
    "6": "info",
    "7": "debug",
}


_WHOLE_VERSION_RE = re.compile(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?\s*")
_VERSION_LINE_RE = re.compile(r"^\s*version:\s*v?(\d+)\.(\d+)(?:\.(\d+))?", re.I | re.M)
_ANY_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def version_tuple(version: str) -> tuple[int, int, int] | None:
    """Parse a version from a tag or from a binary's ``-version`` output.

    The text may be a bare version (``v0.35.6``, ``0.35``), or program
    output. In output, the ``Version:`` line wins over any other number, so
    ``Core version: 0.35.0`` or ``built with go1.22.3`` cannot be mistaken
    for the program version. Only if there is no such line does the first
    ``X.Y.Z`` anywhere count.

    Args:
        version: Version text or program output.

    Returns:
        ``(major, minor, patch)`` (a missing patch is 0), or None.
    """
    text = version or ""
    match = (
        _WHOLE_VERSION_RE.fullmatch(text)
        or _VERSION_LINE_RE.search(text)
        or _ANY_VERSION_RE.search(text)
    )
    if not match:
        return None
    return int(match[1]), int(match[2]), int(match[3] or 0)


def is_new_generation(version: str | None) -> bool:
    """Return whether a version is NPS/NPC 0.35 or later.

    An unknown version counts as the old generation, so the 0.34 behaviour is
    the fallback everywhere.
    """
    parsed = version_tuple(version or "")
    return parsed is not None and parsed >= NEW_GENERATION


def render_nps_conf(
    template: str,
    variables: dict[str, Any],
    version: str | None = None,
) -> str:
    """Render ``nps.conf`` for the NPS generation that will read it.

    The 0.34 output is the template as written. For 0.35 and later the
    numeric ``log_level`` becomes its level name and ``runmode`` (not a 0.35
    key) is dropped. Line endings are kept as they are in the template.

    Args:
        template: Template text with ``{name}`` placeholders.
        variables: Template variables.
        version: Target NPS version; None or unknown keeps the 0.34 form.

    Returns:
        The rendered configuration.
    """
    text = render_template(template, variables)
    if not is_new_generation(version):
        return text

    lines: list[str] = []
    for line in text.split("\n"):
        eol = "\r" if line.endswith("\r") else ""
        key, _, value = line.removesuffix("\r").partition("=")
        key, value = key.strip(), value.strip()
        if key == "runmode":
            continue
        if key == "log_level" and value in _LEGACY_LOG_LEVELS:
            line = f"log_level={_LEGACY_LOG_LEVELS[value]}{eol}"
        lines.append(line)
    return "\n".join(lines)


def npc_install_args(server_addrs: str, vkey: str, tls_enable: bool) -> tuple[str, str]:
    """Build the ``npc install`` arguments for both NPC generations.

    NPC 0.34 takes ``-server/-vkey/-tls_enable``. NPC 0.35 deprecates those
    and takes one ``-launch`` link per server, which is also how it keeps the
    vkey out of the service definition.

    Args:
        server_addrs: Comma-separated ``host:port`` list.
        vkey: Client verification key.
        tls_enable: Whether the connection uses TLS.

    Returns:
        ``(legacy_args, launch_args)``, both shell-ready.
    """
    tls_arg = "-tls_enable=true" if tls_enable else ""
    legacy = f'-server="{server_addrs}" -vkey="{vkey}" {tls_arg}'.rstrip()

    carrier = "tls" if tls_enable else "tcp"
    key = quote(vkey, safe="")
    addrs = [a.strip() for a in server_addrs.split(",") if a.strip()]
    launch = " ".join(
        f'-launch="npc://{key}@{addr}?type={carrier}#connection-{i}"'
        for i, addr in enumerate(addrs, 1)
    )
    return legacy, launch


def _npc_args_shell(npc_bin: str, legacy: str, launch: str) -> str:
    """Return shell that sets ``NPC_ARGS`` from the installed NPC version.

    The caller runs ``eval ... npc install $NPC_ARGS`` so the quotes inside
    the stored arguments are parsed as shell quoting.
    """
    legacy = legacy.replace("'", "'\\''")
    launch = launch.replace("'", "'\\''")
    return f"""NPC_VER=$({npc_bin} -version 2>/dev/null | sed -n 's/^Version: *v\\{{0,1\\}}\\([0-9][0-9.]*\\).*/\\1/p' | head -1)
NPC_ARGS='{legacy}'
if [ -n "$NPC_VER" ] && [ "$(printf '%s\\n' 0.35.0 "$NPC_VER" | sort -V | head -1)" = "0.35.0" ]; then
    NPC_ARGS='{launch}'
    echo "NPC $NPC_VER: using -launch"
else
    echo "NPC ${{NPC_VER:-unknown}}: using -server/-vkey"
fi"""


def install_nps(
    ssh_host: str,
    nps_conf: str,
    version: str = DEFAULT_NPS_VERSION,
    release_url: str | None = None,
    timeout: int = 120,
) -> DeployResult:
    """Install NPS on a remote server.

    Uses NPS's built-in install command which properly sets up
    /etc/nps/conf and /etc/nps/web directories.

    Downloads from multiple mirror sources (jsdelivr CDN, GitHub) with fallback.

    Args:
        ssh_host: SSH host to install on.
        nps_conf: NPS configuration file content.
        version: NPS version to install (e.g., "v0.34.1").
        release_url: Custom URL to download NPS release tarball (overrides mirrors).
        timeout: Command timeout in seconds.

    Returns:
        DeployResult with installation status.
    """
    # Build download URLs — use ${ARCH} shell variable for runtime expansion
    if release_url:
        # Use custom URL only
        urls = [release_url]
    else:
        # Use mirror sources with shell variable for arch
        urls = get_download_urls(version, arch="${ARCH}")

    # Build URL list for shell script
    urls_shell = " ".join(f'"{url}"' for url in urls)

    install_script = f"""
set -e

cd /tmp

# Detect architecture
UNAME_ARCH=$(uname -m)
case "$UNAME_ARCH" in
    x86_64)        ARCH="amd64" ;;
    aarch64)       ARCH="arm64" ;;
    armv7l|armv6l) ARCH="arm" ;;
    *)  echo "Error: Unsupported architecture: $UNAME_ARCH"; exit 1 ;;
esac
echo "Detected arch: $UNAME_ARCH -> $ARCH"

# Download with fallback mirrors
URLS=({urls_shell})
DOWNLOADED=0

for url in "${{URLS[@]}}"; do
    echo "Trying $url ..."
    if curl -sfSL --connect-timeout 10 -o nps.tar.gz "$url"; then
        if [ -s nps.tar.gz ]; then
            echo "Downloaded successfully from $url"
            DOWNLOADED=1
            break
        fi
    fi
    echo "Failed, trying next mirror..."
done

if [ "$DOWNLOADED" -ne 1 ]; then
    echo "Error: Failed to download NPS from all mirrors"
    exit 1
fi

echo "Extracting..."
tar -xzf nps.tar.gz

# Pre-copy binary to ensure it's deployed even if nps install's internal copy fails
echo "Deploying NPS binary..."
chmod +x /tmp/nps
cp /tmp/nps /usr/bin/nps

# Preserve TLS certificates: nps install renames existing certs to .bak and
# does not regenerate them, which leaves the service without a valid cert.
CERT_BACKUP=/tmp/nps-certs-preserve
rm -rf "$CERT_BACKUP"
mkdir -p "$CERT_BACKUP"
chmod 700 "$CERT_BACKUP"
for cert in server.key server.pem; do
    if [ -f "/etc/nps/conf/$cert" ]; then
        cp -p "/etc/nps/conf/$cert" "$CERT_BACKUP/$cert"
    fi
done

# Restore on normal exit and on timeout/interrupt, since the SSH session can
# disappear while nps install is running.
restore_certs() (
    for cert in server.key server.pem; do
        if [ ! -f "/etc/nps/conf/$cert" ] && [ -f "$CERT_BACKUP/$cert" ]; then
            cp -p "$CERT_BACKUP/$cert" "/etc/nps/conf/$cert"
            echo "Restored TLS certificate: $cert"
        fi
    done
    rm -rf "$CERT_BACKUP"
)
trap restore_certs EXIT
trap 'exit 1' HUP INT TERM

echo "Running NPS install..."
NPS_INSTALL_OUTPUT=$(/tmp/nps install 2>&1) || true
echo "$NPS_INSTALL_OUTPUT"
if echo "$NPS_INSTALL_OUTPUT" | grep -qi "failed"; then
    echo "Warning: nps install reported issues, will verify and apply fallback if needed"
fi

restore_certs
trap - EXIT HUP INT TERM

echo "Cleaning up..."
rm -f /tmp/nps.tar.gz /tmp/nps
rm -rf /tmp/web /tmp/conf

echo "Writing configuration..."
cat > /etc/nps/conf/nps.conf << 'EOFCONF'
{nps_conf}
EOFCONF

echo "Initializing data files..."
[ -f /etc/nps/conf/clients.json ] || echo '[]' > /etc/nps/conf/clients.json
[ -f /etc/nps/conf/hosts.json ] || echo '[]' > /etc/nps/conf/hosts.json
[ -f /etc/nps/conf/tasks.json ] || echo '[]' > /etc/nps/conf/tasks.json
[ -f /etc/nps/conf/global.json ] || echo '{{}}' > /etc/nps/conf/global.json

# Fallback: create systemd service file if nps install failed to create it
{_nps_service_fallback_block()}

echo "Starting NPS service..."
systemctl daemon-reload
systemctl enable Nps
systemctl start Nps || true

echo "Verifying deployment..."
sleep 2

# Hard verification — fail deploy if critical checks fail
NPS_BIN=$(command -v nps 2>/dev/null || echo "")
if [ -z "$NPS_BIN" ] || [ ! -f "$NPS_BIN" ]; then
    echo "Error: NPS binary not found after install"
    exit 1
fi

if [ ! -f /etc/systemd/system/Nps.service ]; then
    echo "Error: Nps.service not found after install"
    exit 1
fi

if ! systemctl is-active --quiet Nps; then
    echo "Error: NPS service failed to start"
    systemctl status Nps --no-pager || true
    exit 1
fi

echo "NPS installed and running successfully."
"""

    return ssh_execute(ssh_host, install_script, timeout)


def uninstall_nps(
    ssh_host: str,
    timeout: int = 60,
) -> DeployResult:
    """Uninstall NPS from a remote server.

    Handles both Nps.service (from nps install) and nps.service (manual).
    Removes files from /opt/nps, /usr/bin/nps, /usr/local/bin/nps, and /etc/nps.

    Args:
        ssh_host: SSH host to uninstall from.
        timeout: Command timeout in seconds.

    Returns:
        DeployResult with uninstallation status.
    """
    uninstall_script = """
set -e

echo "Stopping NPS service..."
# Handle both Nps.service (from nps install) and nps.service (manual)
systemctl stop Nps 2>/dev/null || true
systemctl stop nps 2>/dev/null || true
systemctl disable Nps 2>/dev/null || true
systemctl disable nps 2>/dev/null || true

echo "Removing systemd service..."
rm -f /etc/systemd/system/Nps.service
rm -f /etc/systemd/system/nps.service
systemctl daemon-reload

echo "Removing NPS files..."
# Check /opt/nps first
if [ -d /opt/nps ]; then
    echo "  Found /opt/nps, removing..."
    rm -rf /opt/nps
fi

# Check /usr/bin/nps
if [ -f /usr/bin/nps ]; then
    echo "  Found /usr/bin/nps, removing..."
    rm -f /usr/bin/nps
fi

# Check /usr/local/bin/nps
if [ -f /usr/local/bin/nps ]; then
    echo "  Found /usr/local/bin/nps, removing..."
    rm -f /usr/local/bin/nps
fi

echo "Removing configuration..."
rm -rf /etc/nps

echo "NPS uninstalled successfully."
"""

    return ssh_execute(ssh_host, uninstall_script, timeout)


def upgrade_nps(
    ssh_host: str,
    nps_conf: str | None = None,
    version: str = DEFAULT_NPS_VERSION,
    release_url: str | None = None,
    timeout: int = 120,
) -> DeployResult:
    """Upgrade NPS binary on a remote server, preserving all data files.

    Unlike uninstall+install, this only replaces the binary and optionally
    updates nps.conf. Data files (clients.json, hosts.json, tasks.json,
    global.json) are never touched.

    Args:
        ssh_host: SSH host to upgrade on.
        nps_conf: New NPS configuration content. If None, keeps existing config.
        version: NPS version to install (e.g., "v0.34.7").
        release_url: Custom URL to download NPS release tarball (overrides mirrors).
        timeout: Command timeout in seconds.

    Returns:
        DeployResult with upgrade status.
    """
    # Build download URLs — use ${ARCH} shell variable for runtime expansion
    if release_url:
        urls = [release_url]
    else:
        urls = get_download_urls(version, arch="${ARCH}")

    urls_shell = " ".join(f'"{url}"' for url in urls)

    # Build config update block
    if nps_conf:
        config_block = f"""
echo "Updating nps.conf..."
cat > /etc/nps/conf/nps.conf << 'EOFCONF'
{nps_conf}
EOFCONF
"""
    else:
        config_block = 'echo "Keeping existing nps.conf"'

    upgrade_script = f"""
set -e

# Detect architecture
UNAME_ARCH=$(uname -m)
case "$UNAME_ARCH" in
    x86_64)        ARCH="amd64" ;;
    aarch64)       ARCH="arm64" ;;
    armv7l|armv6l) ARCH="arm" ;;
    *)  echo "Error: Unsupported architecture: $UNAME_ARCH"; exit 1 ;;
esac
echo "Detected arch: $UNAME_ARCH -> $ARCH"

# Verify NPS is installed
if [ ! -d /etc/nps/conf ]; then
    echo "Error: NPS is not installed (/etc/nps/conf not found)"
    exit 1
fi

echo "Backing up data files..."
mkdir -p /etc/nps/conf/backup
for f in clients.json hosts.json tasks.json global.json; do
    if [ -f /etc/nps/conf/$f ]; then
        cp /etc/nps/conf/$f /etc/nps/conf/backup/$f
        echo "  backed up $f"
    fi
done

echo "Stopping NPS service..."
systemctl stop Nps 2>/dev/null || systemctl stop nps 2>/dev/null || true

cd /tmp

# Download with fallback mirrors
URLS=({urls_shell})
DOWNLOADED=0

for url in "${{URLS[@]}}"; do
    echo "Trying $url ..."
    if curl -sfSL --connect-timeout 10 -o nps.tar.gz "$url"; then
        if [ -s nps.tar.gz ]; then
            echo "Downloaded successfully from $url"
            DOWNLOADED=1
            break
        fi
    fi
    echo "Failed, trying next mirror..."
done

if [ "$DOWNLOADED" -ne 1 ]; then
    echo "Error: Failed to download NPS from all mirrors"
    echo "Restarting NPS with old binary..."
    systemctl start Nps 2>/dev/null || systemctl start nps 2>/dev/null || true
    exit 1
fi

echo "Extracting..."
tar -xzf nps.tar.gz

echo "Replacing binary..."
NPS_BIN=$(command -v nps 2>/dev/null || echo "/usr/bin/nps")
chmod +x /tmp/nps
cp /tmp/nps "$NPS_BIN"

echo "Updating web assets..."
if [ -d /tmp/web ] && [ -d /etc/nps/web ]; then
    rm -rf /etc/nps/web
    cp -r /tmp/web /etc/nps/web
fi

echo "Cleaning up download..."
rm -f /tmp/nps.tar.gz /tmp/nps
rm -rf /tmp/web /tmp/conf

{config_block}

echo "Verifying data files..."
RESTORE_NEEDED=0
for f in clients.json hosts.json tasks.json global.json; do
    if [ -f /etc/nps/conf/backup/$f ] && [ ! -f /etc/nps/conf/$f ]; then
        echo "  restoring $f from backup"
        cp /etc/nps/conf/backup/$f /etc/nps/conf/$f
        RESTORE_NEEDED=1
    fi
done

if [ "$RESTORE_NEEDED" -eq 1 ]; then
    echo "Warning: some data files were restored from backup"
fi

# Fallback: create systemd service file if missing (e.g. after VPS reimage)
{_nps_service_fallback_block()}

echo "Starting NPS service..."
systemctl daemon-reload
systemctl start Nps 2>/dev/null || systemctl start nps 2>/dev/null || true

echo "Verifying deployment..."
sleep 2

NPS_BIN=$(command -v nps 2>/dev/null || echo "")
if [ -z "$NPS_BIN" ] || [ ! -f "$NPS_BIN" ]; then
    echo "Error: NPS binary not found after upgrade"
    exit 1
fi

if ! systemctl is-active --quiet Nps 2>/dev/null && ! systemctl is-active --quiet nps 2>/dev/null; then
    echo "Error: NPS service failed to start after upgrade"
    systemctl status Nps --no-pager 2>/dev/null || systemctl status nps --no-pager 2>/dev/null || true
    exit 1
fi

echo "NPS upgraded and running successfully."

echo "Cleaning up backup..."
rm -rf /etc/nps/conf/backup
"""

    return ssh_execute(ssh_host, upgrade_script, timeout)


def check_nps_status(ssh_host: str) -> DeployResult:
    """Check NPS status on a remote server.

    Args:
        ssh_host: SSH host to check.

    Returns:
        DeployResult with status information.
    """
    check_script = """
echo "=== NPS Version ==="
nps --version 2>/dev/null || echo "NPS not installed"

echo ""
echo "=== Service Status ==="
systemctl is-active Nps 2>/dev/null || systemctl is-active nps 2>/dev/null || echo "Not running"

echo ""
echo "=== Listening Ports ==="
ss -tlnp 2>/dev/null | grep nps || echo "No ports"
"""

    return ssh_execute(ssh_host, check_script, timeout=30)


def install_npc(
    ssh_host: str,
    server_addrs: str,
    vkey: str,
    tls_enable: bool = True,
    version: str = DEFAULT_NPC_VERSION,
    release_url: str | None = None,
    timeout: int = 600,
    ssh_user: str = "",
    http_proxy: str = "",
) -> DeployResult:
    """Install NPC on a remote server.

    Uses NPC's built-in install command with no-config mode.
    Downloads from multiple mirror sources (jsdelivr CDN, GitHub) with fallback.

    Args:
        ssh_host: SSH host to install on.
        server_addrs: Comma-separated server addresses (e.g., "host1:51235,host2:51235").
        vkey: Client verification key.
        tls_enable: Whether to enable TLS connection.
        version: NPC version to install (e.g., "v0.34.1").
        release_url: Custom URL to download NPC release tarball (overrides mirrors).
        timeout: Command timeout in seconds.
        ssh_user: SSH login user (overrides SSH config default).
        http_proxy: HTTP proxy URL for curl downloads (e.g., "http://host:port").

    Returns:
        DeployResult with installation status.
    """
    # Build download URLs — use ${ARCH} shell variable for runtime expansion
    if release_url:
        urls = [release_url]
    else:
        urls = get_npc_download_urls(version, arch="${ARCH}")

    # Build URL list for shell script
    urls_shell = " ".join(f'"{url}"' for url in urls)

    # Build install arguments for both NPC generations
    legacy_args, launch_args = npc_install_args(server_addrs, vkey, tls_enable)

    # Build proxy env for curl
    proxy_env = (
        f'export http_proxy="{http_proxy}" https_proxy="{http_proxy}"'
        if http_proxy
        else ""
    )

    # Sudo prefix for non-root SSH users
    sudo = _sudo_prefix(ssh_user)

    install_script = f"""
set -e

cd /tmp

# Pre-flight checks
echo "=== Pre-flight ==="
echo "User: $(whoami)"
echo "Disk /tmp: $(df -h /tmp 2>/dev/null | tail -1)"

# Detect architecture
UNAME_ARCH=$(uname -m)
case "$UNAME_ARCH" in
    x86_64)        ARCH="amd64" ;;
    aarch64)       ARCH="arm64" ;;
    armv7l|armv6l) ARCH="arm" ;;
    *)  echo "Error: Unsupported architecture: $UNAME_ARCH"; exit 1 ;;
esac
echo "Detected arch: $UNAME_ARCH -> $ARCH"

# Set proxy if configured
{proxy_env}
{f'echo "Using HTTP proxy: {http_proxy}"' if http_proxy else ""}

# Download with fallback mirrors
URLS=({urls_shell})
DOWNLOADED=0

for url in "${{URLS[@]}}"; do
    echo "Trying $url ..."
    if curl -fSL --connect-timeout 10 -o npc.tar.gz "$url" 2>&1; then
        if [ -s npc.tar.gz ]; then
            echo "Downloaded successfully from $url ($(stat -c%s npc.tar.gz 2>/dev/null || stat -f%z npc.tar.gz 2>/dev/null) bytes)"
            DOWNLOADED=1
            break
        else
            echo "Download produced empty file"
        fi
    else
        echo "curl exit code: $?"
    fi
    rm -f npc.tar.gz
    echo "Failed, trying next mirror..."
done

if [ "$DOWNLOADED" -ne 1 ]; then
    echo "Error: Failed to download NPC from all mirrors"
    exit 1
fi

echo "Extracting..."
tar -xzf npc.tar.gz || {{ echo "Error: Failed to extract tarball"; exit 1; }}

echo "Stopping existing NPC service if running..."
{sudo}npc stop 2>/dev/null || true

echo "Uninstalling existing NPC if present..."
{sudo}/tmp/npc uninstall 2>/dev/null || true
{sudo}systemctl daemon-reload 2>/dev/null || true

echo "Installing NPC..."
chmod +x /tmp/npc
{sudo}cp /tmp/npc /usr/local/bin/npc
{_npc_args_shell("/usr/local/bin/npc", legacy_args, launch_args)}
eval {sudo}/usr/local/bin/npc install $NPC_ARGS || {{ echo "Error: npc install failed"; exit 1; }}

echo "Cleaning up..."
rm -f /tmp/npc.tar.gz /tmp/npc

echo "Starting NPC service..."
{sudo}npc start || {{ echo "Error: npc start failed"; exit 1; }}

echo "Checking service status..."
sleep 2
if npc status 2>/dev/null | grep -q "running"; then
    echo "NPC installed and running successfully."
else
    echo "Warning: NPC service may not be running properly."
    npc status || true
fi
"""

    return ssh_execute(ssh_host, install_script, timeout, ssh_user=ssh_user)


def uninstall_npc(
    ssh_host: str,
    timeout: int = 60,
    ssh_user: str = "",
) -> DeployResult:
    """Uninstall NPC from a remote server.

    Args:
        ssh_host: SSH host to uninstall from.
        timeout: Command timeout in seconds.
        ssh_user: SSH login user (overrides SSH config default).

    Returns:
        DeployResult with uninstallation status.
    """
    sudo = _sudo_prefix(ssh_user)

    uninstall_script = f"""
set -e

echo "Stopping NPC service..."
{sudo}npc stop 2>/dev/null || true

echo "Uninstalling NPC..."
{sudo}npc uninstall 2>/dev/null || true
{sudo}systemctl daemon-reload 2>/dev/null || true

echo "Removing NPC files..."
{sudo}rm -f /usr/bin/npc /usr/local/bin/npc

echo "NPC uninstalled successfully."
"""

    return ssh_execute(ssh_host, uninstall_script, timeout, ssh_user=ssh_user)


def check_npc_status(ssh_host: str, ssh_user: str = "") -> DeployResult:
    """Check NPC status on a remote server.

    Args:
        ssh_host: SSH host to check.

    Returns:
        DeployResult with status information.
    """
    check_script = """
echo "=== NPC Version ==="
npc --version 2>/dev/null || echo "NPC not installed"

echo ""
echo "=== Service Status ==="
npc status 2>/dev/null || echo "Not running or not installed"
"""

    return ssh_execute(ssh_host, check_script, timeout=30, ssh_user=ssh_user)


def reconfig_npc(
    ssh_host: str,
    server_addrs: str,
    vkey: str,
    tls_enable: bool = True,
    ssh_user: str = "",
    timeout: int = 60,
) -> DeployResult:
    """Reconfigure NPC on a remote server without re-downloading the binary.

    Stops the existing NPC, uninstalls it, re-runs `npc install` with updated
    server addresses and vkey, then starts the service. The existing binary at
    /usr/local/bin/npc is reused.

    Args:
        ssh_host: SSH host to reconfigure.
        server_addrs: Comma-separated server addresses.
        vkey: Client verification key.
        tls_enable: Whether to enable TLS connection.
        ssh_user: SSH login user.
        timeout: Command timeout in seconds.

    Returns:
        DeployResult with reconfiguration status.
    """
    legacy_args, launch_args = npc_install_args(server_addrs, vkey, tls_enable)
    sudo = _sudo_prefix(ssh_user)

    reconfig_script = f"""
set -e

# Verify NPC binary exists
if ! command -v npc &>/dev/null && [ ! -f /usr/local/bin/npc ]; then
    echo "Error: NPC binary not found. Use 'client install' first."
    exit 1
fi

echo "Stopping NPC service..."
{sudo}npc stop 2>/dev/null || true

echo "Uninstalling existing NPC config..."
{sudo}npc uninstall 2>/dev/null || true
{sudo}systemctl daemon-reload 2>/dev/null || true

echo "Reinstalling NPC with new configuration..."
{_npc_args_shell("npc", legacy_args, launch_args)}
eval {sudo}npc install $NPC_ARGS || {{ echo "Error: npc install failed"; exit 1; }}

echo "Starting NPC service..."
{sudo}npc start || {{ echo "Error: npc start failed"; exit 1; }}

echo "Checking service status..."
sleep 2
if npc status 2>/dev/null | grep -q "running"; then
    echo "NPC reconfigured and running successfully."
else
    echo "Warning: NPC service may not be running properly."
    npc status || true
fi
"""

    return ssh_execute(ssh_host, reconfig_script, timeout, ssh_user=ssh_user)


def reconfig_nps(
    ssh_host: str,
    nps_conf: str,
    timeout: int = 60,
) -> DeployResult:
    """Reconfigure NPS on a remote server without re-downloading the binary.

    Overwrites the NPS configuration file and restarts the service.

    Args:
        ssh_host: SSH host to reconfigure.
        nps_conf: New NPS configuration file content.
        timeout: Command timeout in seconds.

    Returns:
        DeployResult with reconfiguration status.
    """
    reconfig_script = f"""
set -e

# Verify NPS is installed
if [ ! -f /etc/nps/conf/nps.conf ]; then
    echo "Error: NPS not installed (/etc/nps/conf/nps.conf not found). Use 'edge install' first."
    exit 1
fi

echo "Writing new configuration..."
cat > /etc/nps/conf/nps.conf << 'EOFCONF'
{nps_conf}
EOFCONF

echo "Restarting NPS service..."
systemctl restart Nps || {{ echo "Error: Failed to restart NPS"; exit 1; }}

echo "Checking service status..."
sleep 2
if systemctl is-active --quiet Nps; then
    echo "NPS reconfigured and running successfully."
else
    echo "Warning: NPS service may not be running properly."
    systemctl status Nps --no-pager || true
fi
"""

    return ssh_execute(ssh_host, reconfig_script, timeout)


def restart_npc(ssh_host: str, ssh_user: str = "") -> DeployResult:
    """Restart NPC service on a remote server.

    Args:
        ssh_host: SSH host to restart NPC on.

    Returns:
        DeployResult with restart status.
    """
    sudo = _sudo_prefix(ssh_user)

    restart_script = f"""
echo "Restarting NPC service..."
{sudo}npc restart 2>/dev/null || {{
    echo "Failed to restart NPC"
    exit 1
}}

sleep 2
echo "Checking service status..."
npc status 2>/dev/null || echo "Status check failed"
"""

    return ssh_execute(ssh_host, restart_script, timeout=30, ssh_user=ssh_user)
