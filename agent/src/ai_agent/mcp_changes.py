"""MCP server: change configuration files and install packages.

    read_config       read a file under /etc (secrets masked)
    writable_files    which files the agent may change
    edit_config       replace one exact passage in a file
    create_config     create a new file, e.g. a drop-in in logind.conf.d
    list_changes      the recorded changes
    undo_change       put a file back as it was before a change
    install_package   build and install a package with lpkg (in the background)
    package_job       how an installation is going

The agent runs as the user "ai" and cannot write anything itself. The
changing tools ask the root helper ai-changesd (changesd.py) over
/run/ai-changes.sock. It checks the file or package against the polkit rule
50-ai-changes.rules, asks polkit, takes a btrfs snapshot and records the
change, so that it can be undone with undo_change or `sudo ai-changes undo`.
This server checks the same lists first (from a world-readable copy of the
rule) to give a clear answer before anything is asked.

Edits are made by replacing exact text rather than by writing whole files:
read_config masks secrets, and a whole file written back would replace them
with [REDACTED]. Text containing [REDACTED] is refused.

Run as a stdio MCP server:  ai-mcp-changes
"""

from __future__ import annotations

import logging
import os
import re
import subprocess

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import changes, changesd, snapshot
from .config import ConfigError, load_config
from .mcp_common import READ_ONLY, audit, setup_logging
from .redact import redact

SOCKET = os.environ.get("AI_CHANGES_SOCKET", "/run/ai-changes.sock")
MAX_LIST = 100
JOB_RE = re.compile(r"^ai-lpkg-[a-z0-9_.-]+-\d{8}-\d{6}\.service$")
JOB_LOG_LINES = 40

CHANGES = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                          idempotentHint=False, openWorldHint=False)
# Builds and installs software as root: the widest change the agent can make.
INSTALLS = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                           idempotentHint=False, openWorldHint=True)

log = logging.getLogger("ai-mcp-changes")

server = MCPServer(
    "changes",
    instructions=(
        "Change configuration files under /etc and install packages, through a "
        "root helper that takes a btrfs snapshot first and records every change. "
        "Only the files listed by writable_files can be changed; anything else "
        "(unit files, PAM, sudoers, udev rules, ...) is for the user, so give "
        "them the exact change instead. Always read_config first, then "
        "edit_config with old_text quoted exactly from the file. Prefer a new "
        "drop-in (create_config, e.g. /etc/systemd/logind.conf.d/50-ai.conf) "
        "over editing a distribution file. After a change, say what it does "
        "and which service must be restarted (actions.restart_service where "
        "allowed). Every change can be undone with undo_change. "
        "install_package builds from the system's lpkg recipes and can take "
        "long: start it, then follow it with package_job."),
)


def _config():
    try:
        return load_config()
    except ConfigError as exc:
        raise ToolError(f"agent.toml: {exc}") from None


def _policy() -> changes.Policy:
    try:
        return changes.Policy.load(changes.RULES_COPY)
    except changes.ChangeError as exc:
        raise ToolError(str(exc)) from None


def _ask(op: dict) -> dict:
    try:
        return changesd.request(op, SOCKET)
    except changes.ChangeError as exc:
        raise ToolError(str(exc)) from None


def _reason(reason: str) -> str:
    try:
        return changes.clean_reason(reason)
    except changes.ChangeError as exc:
        raise ToolError(str(exc)) from None


def _check_writable(path: str) -> None:
    if not changes.valid_path(path):
        raise ToolError(f"not a normalized path under /etc: {path!r}")
    if not _policy().may_write(path):
        raise ToolError(f"{path} is not one of the files you may change (see "
                        "writable_files). Give the user the exact change to make instead")


def _changed(reply: dict) -> dict:
    out = dict(reply["change"])
    out["diff"] = redact(reply["diff"])
    if out.get("snapshot") is None:
        out["note"] = "no snapshot was taken ([changes] require_snapshot = false)"
    return out


@server.tool(annotations=READ_ONLY)
def read_config(path: str) -> dict:
    """Read a text file under /etc, e.g. /etc/bluetooth/main.conf. Secrets
    (passwords, keys, tokens) are shown as [REDACTED]. Also says whether you
    may change the file."""
    audit(log, "read_config", path=path)
    if not changes.valid_path(path):
        raise ToolError(f"not a normalized path under /etc: {path!r}")
    if snapshot._skipped(path, tuple(_config().privacy.never_read)):
        raise ToolError(f"{path} is never read by the agent ([privacy] never_read)")
    try:
        st = changes.check_target(path, changes.ROOT)
        if st is None:
            return {"path": path, "exists": False, "writable": _policy().may_write(path)}
        text = changes.read_text(path, changes.ROOT)
    except changes.ChangeError as exc:
        raise ToolError(str(exc)) from None
    except PermissionError:
        raise ToolError(f"{path} is not readable by the agent") from None
    return {"path": path, "exists": True, "writable": _policy().may_write(path),
            "text": redact(text)}


@server.tool(annotations=READ_ONLY)
def writable_files() -> dict:
    """The files you may change or create (patterns: * is any name, ** any
    path), and the packages you may not install."""
    audit(log, "writable_files")
    policy = _policy()
    return {"writable": policy.writable, "never": policy.protected,
            "packages_not_allowed": policy.denied_packages,
            "snapshot_required": _config().changes.require_snapshot}


@server.tool(annotations=CHANGES)
def edit_config(path: str, old_text: str, new_text: str, reason: str) -> dict:
    """Change a file by replacing old_text, which must occur exactly once in
    the file (quote whole lines from read_config), with new_text. A snapshot
    is taken first and the change is recorded. Returns the change id and the
    diff. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "edit_config", path=path, reason=reason)
    _check_writable(path)
    if changes.REDACTED in old_text + new_text:
        raise ToolError("the text contains [REDACTED], a masked secret: change only lines "
                        "without secrets, or give the user the change to make")
    return _changed(_ask({"op": "edit", "path": path, "old": old_text, "new": new_text,
                          "reason": reason}))


@server.tool(annotations=CHANGES)
def create_config(path: str, content: str, reason: str) -> dict:
    """Create a new file, e.g. a drop-in such as
    /etc/systemd/logind.conf.d/50-ai.conf. Missing directories are created.
    Existing files are changed with edit_config instead. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "create_config", path=path, reason=reason)
    _check_writable(path)
    return _changed(_ask({"op": "create", "path": path, "content": content, "reason": reason}))


@server.tool(annotations=READ_ONLY)
def list_changes(limit: int = 20) -> list[dict]:
    """The latest recorded changes to files, newest last: id, time, file,
    reason, who (agent or a user), and the snapshot taken first."""
    audit(log, "list_changes", limit=limit)
    rows = changes.list_changes()
    return [changes.public(i) for i in rows[-max(1, min(limit, MAX_LIST)):]]


@server.tool(annotations=CHANGES)
def undo_change(change_id: str, reason: str) -> dict:
    """Put a file back as it was before the change (from list_changes). A file
    the change created is removed. Refused if the file has been changed since.
    `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "undo_change", change_id=change_id, reason=reason)
    return _changed(_ask({"op": "undo", "id": change_id, "reason": reason}))


@server.tool(annotations=INSTALLS)
def install_package(name: str, reason: str) -> dict:
    """Build and install (or upgrade) a package from the system's lpkg
    recipes, e.g. "kladd". It runs in the background as a system job, since
    a build can take an hour; lpkg takes a snapshot before installing.
    Follow it with package_job. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "install_package", name=name, reason=reason)
    if not changes.PACKAGE_RE.match(name or ""):
        raise ToolError(f"not a package name: {name!r}")
    if not _policy().may_install(name):
        raise ToolError(f"{name} may not be installed by you (the kernel, drivers and "
                        f"goose are for the user): sudo lpkg install {name}")
    return _ask({"op": "install", "package": name, "reason": reason})


def _run(argv: list[str]) -> str:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False,
                              env={"PATH": changesd.SYSTEM_PATH, "LC_ALL": "C.UTF-8",
                                   "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": ""})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"{argv[0]}: {exc}") from None
    return proc.stdout


@server.tool(annotations=READ_ONLY)
def package_job(job: str = "") -> dict:
    """How an installation started by install_package is going: running,
    finished or failed, with the last lines of its log. Without `job`, lists
    the installations that are running or have failed."""
    audit(log, "package_job", job=job)
    if not job:
        out = _run(["systemctl", "list-units", "--all", "--type=service", "--no-legend",
                    "--plain", f"{changesd.JOB_PREFIX}*"])
        return {"jobs": [dict(zip(("job", "load", "active", "sub"), line.split()[:4]))
                         for line in out.splitlines() if line.strip()],
                "note": "finished jobs disappear from this list; ask for one by name"}
    if not JOB_RE.match(job):
        raise ToolError(f"not a job started by install_package: {job!r}")
    props = dict(line.split("=", 1) for line in _run(
        ["systemctl", "show", "--property=LoadState,ActiveState,SubState,Result,"
         "ExecMainStatus", "--", job]).splitlines() if "=" in line)
    lines = _run(["journalctl", "--no-pager", "--output=cat", f"--lines={JOB_LOG_LINES}",
                  f"--unit={job}"]).splitlines()
    if props.get("LoadState") == "loaded":
        state = {"active": "running", "activating": "running", "failed": "failed"}.get(
            props.get("ActiveState", ""), props.get("ActiveState"))
    else:   # a job that succeeded is unloaded by systemd; its log stays
        state = "finished" if any(": installed " in line for line in lines) else "unknown"
    return {"job": job, "state": state, "result": props.get("Result"),
            "log": [redact(line) for line in lines]}


def main() -> None:
    setup_logging("ai-mcp-changes")
    server.run()


if __name__ == "__main__":
    main()
