"""Update checks: compare installed NPS/NPC versions with the latest release."""

from __future__ import annotations

import json
import re
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .deploy import ssh_execute

LATEST_RELEASE_API = "https://api.github.com/repos/djylb/nps/releases/latest"

_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


@dataclass
class UpdateRow:
    """Installed-versus-latest result for one target."""

    name: str
    ssh_host: str
    installed: str | None
    latest: str | None
    state: str
    error: str = ""

    def to_dict(self) -> dict[str, str | None]:
        """Return a JSON-serializable view of the row."""
        return {
            "name": self.name,
            "ssh_host": self.ssh_host,
            "installed": self.installed,
            "latest": self.latest,
            "state": self.state,
            "error": self.error or None,
        }


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Extract the first ``X.Y.Z`` triple from a version string.

    Args:
        text: Text such as ``v0.34.7`` or ``Version: 0.34.7``.

    Returns:
        The version triple, or None when the text holds no version.
    """
    match = _VERSION_RE.search(text)
    if not match:
        return None
    return int(match[1]), int(match[2]), int(match[3])


def fetch_latest_version(timeout: float = 15.0) -> str:
    """Fetch the latest stable NPS release tag from GitHub.

    Args:
        timeout: Request timeout in seconds.

    Returns:
        The release tag, for example ``v0.35.6``.

    Raises:
        RuntimeError: If the request fails or the reply holds no usable tag.
    """
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "nps-ctl"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            tag = json.load(response).get("tag_name", "")
    except Exception as e:
        raise RuntimeError(f"Cannot fetch latest release: {e}") from e
    if parse_version(tag) is None:
        raise RuntimeError(f"Unexpected release tag: {tag!r}")
    return tag


def classify(installed: str | None, latest: str) -> str:
    """Compare an installed version with the latest one.

    Args:
        installed: Installed version text, or None when it is unknown.
        latest: Latest release tag.

    Returns:
        One of ``current``, ``update``, ``ahead`` or ``unknown``.
    """
    have = parse_version(installed) if installed else None
    want = parse_version(latest)
    if have is None or want is None:
        return "unknown"
    if have < want:
        return "update"
    return "current" if have == want else "ahead"


def read_remote_version(ssh_host: str, binary: str, ssh_user: str = "") -> str:
    """Read the version a remote NPS or NPC binary reports.

    Args:
        ssh_host: SSH host to query.
        binary: ``nps`` or ``npc``.
        ssh_user: SSH login user (optional).

    Returns:
        The version triple as ``X.Y.Z``.

    Raises:
        RuntimeError: If SSH fails or the binary reports no version.
    """
    script = (
        f"{binary} --version 2>/dev/null || /usr/local/bin/{binary} --version "
        f"2>/dev/null || /usr/bin/{binary} --version 2>/dev/null"
    )
    result = ssh_execute(ssh_host, script, timeout=30, ssh_user=ssh_user)
    if not result.success and not result.stdout:
        raise RuntimeError(result.message)
    parsed = parse_version(result.stdout)
    if parsed is None:
        raise RuntimeError(f"{binary} not installed or reports no version")
    return ".".join(map(str, parsed))


def check_targets(
    targets: list[tuple[str, str, str]],
    binary: str,
    latest: str,
    *,
    max_workers: int = 4,
    reader: Callable[[str, str, str], str] = read_remote_version,
) -> list[UpdateRow]:
    """Check several hosts concurrently.

    Args:
        targets: ``(name, ssh_host, ssh_user)`` tuples.
        binary: ``nps`` or ``npc``.
        latest: Latest release tag to compare with.
        max_workers: Maximum concurrent SSH sessions.
        reader: Version reader, replaceable in tests.

    Returns:
        One row per target, in input order.
    """

    def one(target: tuple[str, str, str]) -> UpdateRow:
        name, ssh_host, ssh_user = target
        if not ssh_host:
            return UpdateRow(name, "", None, latest, "error", "No SSH host configured")
        try:
            installed = reader(ssh_host, binary, ssh_user)
        except RuntimeError as e:
            return UpdateRow(name, ssh_host, None, latest, "error", str(e))
        return UpdateRow(name, ssh_host, installed, latest, classify(installed, latest))

    with ThreadPoolExecutor(
        max_workers=max(1, min(max_workers, len(targets) or 1))
    ) as pool:
        return list(pool.map(one, targets))
