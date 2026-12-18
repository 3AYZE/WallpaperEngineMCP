"""Read-only diagnostics for code changes after an MCP process started."""

from __future__ import annotations

import hashlib
from pathlib import Path


def source_snapshot(server_file: Path) -> dict[str, str]:
    """Fingerprint local Python source without running it or accessing wallpapers."""
    root = server_file.resolve().parent
    paths = [root / "server.py", *sorted((root / "wallpaper_engine").glob("*.py"))]
    result: dict[str, str] = {}
    for path in paths:
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[relative] = "symlink_not_read"
            continue
        try:
            result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            result[relative] = f"unreadable:{type(exc).__name__}"
    return result


def source_status(server_file: Path, startup_snapshot: dict[str, str]) -> dict:
    """Detect added, removed, or edited source that a live process cannot reload."""
    current = source_snapshot(server_file)
    changed = sorted(
        path for path in startup_snapshot.keys() | current.keys()
        if startup_snapshot.get(path) != current.get(path)
    )
    return {
        "changedSinceStartup": bool(changed),
        "changedFiles": changed,
        "recoveryAction": (
            "Reload the existing MCP connection through the Codex host's supported "
            "config/mcpServer/reload API if exposed; otherwise restart the Codex "
            "desktop application to refresh its stdio tool registry."
            if changed else None
        ),
    }
