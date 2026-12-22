"""ai-changesd: the privileged half of the agent's tools that change files
and install packages (MCP server "changes", mcp_changes.py).

Started by systemd for each connection to /run/ai-changes.sock
(ai-changes.socket, Accept=yes) as root, with the connection on stdin and
stdout. It reads one JSON request, answers with one JSON line and exits.

    {"op": "edit", "path": ..., "old": ..., "new": ..., "reason": ...}
    {"op": "create", "path": ..., "content": ..., "reason": ...}
    {"op": "undo", "id": ..., "reason": ...}
    {"op": "install", "package": ..., "reason": ...}

For a file, in this order:
  1. the path: under /etc, no symbolic links, a regular UTF-8 file of at most
     256 KiB, not in [privacy] never_read
  2. the lists of the polkit rule (changes.Policy), for a clear answer
  3. polkit itself (pkcheck with the path as detail), which decides
  4. a btrfs snapshot (snapshot.agent_before_change); without one the change
     is refused, unless [changes] require_snapshot = false
  5. the new file is written atomically, owner and mode kept, and the change
     is recorded in /var/lib/ai-changes (changes.record)

A package is built and installed by `lpkg install <name>` in a transient
unit ai-lpkg-<name>-<time>.service, started with systemd-run: a build can
take an hour, much longer than a tool call. lpkg takes its own snapshot
before it installs. The MCP server follows the unit with package_job.
"""

from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
from pathlib import Path

from . import changes, snapshot
from .config import ConfigError, load_config
from .snapshotd import authorized, peer_credentials

ACTION_EDIT = "lfs.ainative.changes.edit-file"
ACTION_INSTALL = "lfs.ainative.changes.install-package"
MAX_REQUEST = 4 * 1024 * 1024    # old + new text, JSON-escaped
JOB_PREFIX = "ai-lpkg-"
SYSTEM_PATH = "/usr/bin:/usr/sbin:/bin:/sbin"


class Context:
    """What a request needs from the system; replaced in tests."""

    def __init__(self):
        self.root = changes.ROOT
        self.snapdir = snapshot.SNAPSHOT_DIR
        self.store = changes.STORE
        self.rules = changes.RULES
        self.auth = authorized
        self.run = subprocess.run

    def config(self):
        try:
            return load_config()
        except ConfigError as exc:
            raise changes.ChangeError(f"agent.toml: {exc}") from None

    def snapshot(self, description: str) -> str | None:
        """Id of a snapshot from before the change, or None when allowed without."""
        try:
            return snapshot.agent_before_change(description, self.snapdir, str(self.root))["id"]
        except snapshot.SnapshotError as exc:
            if self.config().changes.require_snapshot:
                raise changes.ChangeError(
                    f"no snapshot could be taken first, so nothing was changed: {exc}") from None
            return None


def _policy(ctx: Context) -> changes.Policy:
    return changes.Policy.load(ctx.rules)


def _check_file(ctx: Context, path: str, pid: int, uid: int) -> None:
    if not changes.valid_path(path):
        raise changes.ChangeError(f"not a path under /etc: {path!r}")
    if snapshot._skipped(path, tuple(ctx.config().privacy.never_read)):
        raise changes.ChangeError(f"{path} is in [privacy] never_read")
    if not _policy(ctx).may_write(path):
        raise changes.ChangeError(f"{path} is not one of the files the agent may change "
                                  "(AI_WRITABLE_FILES in 50-ai-changes.rules)")
    if not ctx.auth(ACTION_EDIT, pid, uid, details={"path": path}):
        raise changes.ChangeError(f"not authorized by polkit ({ACTION_EDIT}, {path})")


def _write(ctx: Context, path: str, before: str | None, after: str, st, reason: str,
           what: str, undoes: str | None = None) -> dict:
    if before == after:
        raise changes.ChangeError("the new text is the same as the old: nothing to change")
    snap = ctx.snapshot(f"before {what} {path}: {reason}"[:snapshot.MAX_DESCRIPTION])
    if after is None:
        (ctx.root / path.lstrip("/")).unlink()
    else:
        changes.write_file(path, after, ctx.root, changes.owner_of(st))
    info = changes.record(path, before, after, reason, st, "agent", snap, undoes, ctx.store,
                          root=ctx.root)
    return {"change": changes.public(info), "diff": changes.make_diff(path, before, after)}


def edit(req: dict, pid: int, uid: int, ctx: Context) -> dict:
    path, old, new = req.get("path"), req.get("old"), req.get("new")
    if not all(isinstance(v, str) for v in (path, old, new)):
        raise changes.ChangeError("edit needs path, old and new as text")
    reason = changes.clean_reason(req.get("reason", ""))
    _check_file(ctx, path, pid, uid)
    st = changes.check_target(path, ctx.root, must_exist=True)
    before = changes.read_text(path, ctx.root)
    after = changes.apply_edit(before, old, new)
    changes.check_text(after, "the result")
    return _write(ctx, path, before, after, st, reason, "editing")


def create(req: dict, pid: int, uid: int, ctx: Context) -> dict:
    path, content = req.get("path"), req.get("content")
    if not isinstance(path, str) or not isinstance(content, str):
        raise changes.ChangeError("create needs path and content as text")
    reason = changes.clean_reason(req.get("reason", ""))
    changes.check_text(content, "content")
    _check_file(ctx, path, pid, uid)
    changes.check_target(path, ctx.root, must_exist=False)
    return _write(ctx, path, None, content, None, reason, "creating")


def undo(req: dict, pid: int, uid: int, ctx: Context) -> dict:
    change_id = req.get("id")
    if not isinstance(change_id, str):
        raise changes.ChangeError("undo needs the id of a change")
    reason = changes.clean_reason(req.get("reason", ""))
    info = changes.get(change_id, ctx.store)
    _check_file(ctx, info["path"], pid, uid)
    info, text = changes.undo_plan(change_id, ctx.root, ctx.store)
    st = changes.check_target(info["path"], ctx.root, must_exist=True)
    before = changes.read_text(info["path"], ctx.root)
    return _write(ctx, info["path"], before, text, st, f"undo of {change_id}: {reason}",
                  "undoing a change to", undoes=change_id)


def unit_name(package: str, stamp: str) -> str:
    return f"{JOB_PREFIX}{package.replace('+', '_')}-{stamp}.service"


def running_jobs(ctx: Context) -> list[str]:
    proc = ctx.run(["systemctl", "list-units", "--type=service", "--state=activating,active",
                    "--no-legend", "--plain", f"{JOB_PREFIX}*"],
                   capture_output=True, text=True, timeout=15, env={"PATH": SYSTEM_PATH})
    return [line.split()[0] for line in proc.stdout.splitlines() if line.strip()]


def install(req: dict, pid: int, uid: int, ctx: Context) -> dict:
    package = req.get("package")
    if not isinstance(package, str) or not changes.PACKAGE_RE.match(package):
        raise changes.ChangeError(f"not a package name: {package!r}")
    reason = changes.clean_reason(req.get("reason", ""))
    if not _policy(ctx).may_install(package):
        raise changes.ChangeError(f"{package} may not be installed by the agent "
                                  "(AI_DENIED_PACKAGES in 50-ai-changes.rules)")
    cfg = ctx.config().changes
    recipe = Path(cfg.recipes) / package / "recipe.toml"
    if not recipe.is_file():
        raise changes.ChangeError(f"there is no recipe for {package} in {cfg.recipes}")
    if not ctx.auth(ACTION_INSTALL, pid, uid, details={"package": package}):
        raise changes.ChangeError(f"not authorized by polkit ({ACTION_INSTALL}, {package})")
    if cfg.require_snapshot:
        try:
            snapshot.check_layout(str(ctx.root), ctx.snapdir)
        except snapshot.SnapshotError as exc:
            raise changes.ChangeError(
                f"lpkg could not take a snapshot first, so nothing was started: {exc}") from None
    busy = running_jobs(ctx)
    if busy:
        raise changes.ChangeError(f"an installation is already running ({busy[0]}): "
                                  "wait for it with package_job")
    unit = unit_name(package, changes._now().strftime("%Y%m%d-%H%M%S"))
    argv = ["systemd-run", f"--unit={unit}", "--no-block",
            f"--description=lpkg install {package} for the AI agent: {reason}",
            "--property=Nice=10", "--property=IOSchedulingClass=idle",
            # The health check right after: which services still run the old files.
            "--property=OnSuccess=ai-health.service",
            "--setenv=HOME=/root", f"--setenv=PATH={SYSTEM_PATH}",
            f"--setenv=LPKG_RECIPES={cfg.recipes}",
            "--", cfg.lpkg, "install", package]
    proc = ctx.run(argv, capture_output=True, text=True, timeout=60, env={"PATH": SYSTEM_PATH})
    if proc.returncode != 0:
        raise changes.ChangeError(f"systemd-run failed: {proc.stderr.strip()}")
    return {"job": unit, "package": package}


OPS = {"edit": edit, "create": create, "undo": undo, "install": install}


def handle(request: dict, pid: int, uid: int, ctx: Context | None = None) -> dict:
    op = OPS.get(request.get("op"))
    if op is None:
        return {"error": f"unsupported operation: {request.get('op')!r}"}
    try:
        return op(request, pid, uid, ctx or Context())
    except changes.ChangeError as exc:
        return {"error": str(exc)}
    except OSError as exc:
        return {"error": f"{exc.filename or ''}: {exc.strerror}".lstrip(": ")}


def _summary(request: dict, reply: dict) -> str:
    if "error" in reply:
        return "error: " + re.sub(r"\s+", " ", reply["error"])[:200]
    if "change" in reply:
        c = reply["change"]
        return f"change={c['id']} path={c['path']} snapshot={c['snapshot']}"
    return f"job={reply.get('job')}"


def serve(sock: socket.socket, handler=handle) -> dict:
    """Answer one request on a connected socket; returns the reply."""
    pid, uid, _ = peer_credentials(sock)
    raw = sock.makefile("rb").readline(MAX_REQUEST)
    try:
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError
    except ValueError:
        request, reply = {}, {"error": "expected one JSON object on one line"}
    else:
        reply = handler(request, pid, uid)
    # The unit sends stderr to the journal: journalctl -u 'ai-changes@*'
    target = request.get("path") or request.get("package") or request.get("id")
    print(f"ai-changesd: pid={pid} uid={uid} op={request.get('op')} target={target} "
          f"reason={json.dumps(request.get('reason'))} result={_summary(request, reply)}",
          file=sys.stderr)
    sock.sendall((json.dumps(reply) + "\n").encode())
    return reply


def main() -> int:
    sock = socket.socket(fileno=sys.stdin.fileno())  # systemd: Accept=yes, StandardInput=socket
    try:
        serve(sock)
    finally:
        sock.detach()
    return 0


def request(op: dict, path: str = "/run/ai-changes.sock", timeout: float = 150) -> dict:
    """Client side, used by the MCP server: send one request, read the reply."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(path)
        except OSError as exc:
            raise changes.ChangeError(
                f"cannot reach the change helper at {path} ({exc}). "
                "Is ai-changes.socket enabled?") from None
        s.sendall((json.dumps(op) + "\n").encode())
        line = s.makefile("rb").readline()
    if not line:
        raise changes.ChangeError("the change helper closed the connection without answering")
    reply = json.loads(line)
    if "error" in reply:
        raise changes.ChangeError(reply["error"])
    return reply


if __name__ == "__main__":
    sys.exit(main())
