"""MCP server: btrfs snapshots of the root file system.

Two tools only read: list_snapshots and snapshot_changes (what changed
under a directory since a snapshot, by type/size/time, never content).
create_snapshot is the agent's first tool that changes the system. It
cannot run here, since the agent has no privileges: it asks the root helper
ai-snapshotd over /run/ai-snapshot.sock, which checks with polkit and may
only create (at most one a minute, the agent's ten newest kept).

Deleting and rolling back are not tools: the agent can only tell the user
the command (`sudo ai-snapshot rollback <id>`).

Run as a stdio MCP server:  ai-mcp-snapshot
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import backup, snapshot, snapshotd
from .config import ConfigError, load_config
from .mcp_common import READ_ONLY, audit, setup_logging

SOCKET = os.environ.get("AI_SNAPSHOT_SOCKET", "/run/ai-snapshot.sock")
MAX_CHANGES = 500

# Changes the system, but adds rather than destroys, and cannot be repeated
# within a minute.
CREATES = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                          idempotentHint=False, openWorldHint=False)

log = logging.getLogger("ai-mcp-snapshot")

server = MCPServer(
    "snapshot",
    instructions=(
        "btrfs snapshots of the root file system (/home is not included). "
        "Take a snapshot with create_snapshot before suggesting or making any "
        "change to the system, and say what it is for in the description. "
        "snapshot_changes shows which files changed since a snapshot, e.g. "
        "what an update did to /etc. You cannot delete snapshots or roll back: "
        "if a rollback is the fix, tell the user the exact command, "
        "`sudo ai-snapshot rollback <id>`, and that it takes effect at the next boot. "
        "backup_status says when /home was last snapshotted and when the last "
        "backup to the external disk was made; you cannot read either."),
)


def _snapdir() -> Path:
    return Path(os.environ.get("AI_SNAPSHOT_DIR", str(snapshot.SNAPSHOT_DIR)))


def _never_read() -> tuple[str, ...]:
    try:
        return tuple(load_config().privacy.never_read)
    except ConfigError:
        return ()


def _public(info: dict) -> dict:
    return {k: info.get(k) for k in ("id", "created", "description", "created_by", "kernel")}


@server.tool(annotations=READ_ONLY)
def list_snapshots() -> list[dict]:
    """Snapshots of the root file system, oldest first: id, time,
    description, who made it (agent or a user name) and the kernel then."""
    audit(log, "list_snapshots")
    return [_public(i) for i in snapshot.list_snapshots(_snapdir())]


@server.tool(annotations=READ_ONLY)
def snapshot_changes(snapshot_id: str, path: str = "/etc", limit: int = 200) -> dict:
    """Files under `path` added, removed or changed since the snapshot
    (compared by type, size and modification time; content is never read).
    Use it to see what an update or a change did, e.g. path="/etc" or
    path="/usr/lib/systemd"."""
    audit(log, "snapshot_changes", snapshot_id=snapshot_id, path=path, limit=limit)
    try:
        return snapshot.changes(snapshot_id, path, _snapdir(), skip=_never_read(),
                                limit=max(1, min(limit, MAX_CHANGES)))
    except (snapshot.SnapshotError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


@server.tool(annotations=READ_ONLY)
def backup_status() -> dict:
    """The hourly snapshots of /home and the backups to the external disk
    (label "ai-backup"): when the newest were made, their ids, whether the
    backup was incremental and the disk encrypted, the free space on it and
    the last error. No file names: you cannot read /home or its snapshots."""
    audit(log, "backup_status")
    return backup.status(by_label=None)


@server.tool(annotations=CREATES)
def create_snapshot(description: str) -> dict:
    """Take a read-only snapshot of the root file system, so that a change
    can be undone. Describe why, e.g. "before enabling bluetooth autostart".
    At most one a minute; only the agent's ten newest are kept."""
    audit(log, "create_snapshot", description=description)
    try:
        reply = snapshotd.request({"op": "create", "description": description}, SOCKET)
    except snapshot.SnapshotError as exc:
        raise ToolError(str(exc)) from exc
    return _public(reply["snapshot"])


def main() -> None:
    setup_logging("ai-mcp-snapshot")
    server.run()


if __name__ == "__main__":
    main()
