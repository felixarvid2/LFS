"""ai-snapshotd: the privileged half of the agent's snapshot tool.

Started by systemd for each connection to /run/ai-snapshot.sock
(ai-snapshot.socket, Accept=yes) as root, with the connection on stdin and
stdout. It reads one JSON request, answers with one JSON line and exits.

The only operation is {"op": "create", "description": "..."}. Deleting and
rolling back are not offered here at all: they are for people, with
`sudo ai-snapshot`.

Who may create is decided by polkit, not by this program: the caller's
process (from SO_PEERCRED) is checked with `pkcheck` against the action
lfs.ainative.snapshot.create. The rule shipped in
/etc/polkit-1/rules.d/50-ai-snapshot.rules allows the user ai.
"""

from __future__ import annotations

import json
import socket
import struct
import subprocess
import sys
from pathlib import Path

from . import snapshot

ACTION_CREATE = "lfs.ainative.snapshot.create"
MAX_REQUEST = 4096


def peer_credentials(sock: socket.socket) -> tuple[int, int, int]:
    """(pid, uid, gid) of the process at the other end of a Unix socket."""
    data = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", data)


def process_start_time(pid: int, proc: Path = Path("/proc")) -> str:
    """Field 22 of /proc/<pid>/stat, which polkit uses to tell processes apart."""
    stat = (proc / str(pid) / "stat").read_text()
    return stat[stat.rindex(")") + 2:].split()[19]


def authorized(action: str, pid: int, uid: int, run=subprocess.run,
               details: dict[str, str] | None = None) -> bool:
    """Ask polkit. Exit status 0 means authorized; anything else is a no
    (1 not authorized, 2 would need authentication, 3 dismissed, 4 error).
    `details` reach the rules as action.lookup(key) (pkcheck --detail)."""
    try:
        subject = f"{pid},{process_start_time(pid)},{uid}"
    except (OSError, IndexError):
        return False
    try:
        argv = ["pkcheck", "--action-id", action, "--process", subject]
        for key, value in (details or {}).items():
            argv += ["--detail", key, value]
        proc = run(argv,
                   capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def handle(request: dict, pid: int, uid: int, auth=authorized,
           create=snapshot.agent_create) -> dict:
    if request.get("op") != "create":
        return {"error": "unsupported operation: only 'create' is offered"}
    description = request.get("description")
    if not isinstance(description, str) or not description.strip():
        return {"error": "a description is required"}
    if not auth(ACTION_CREATE, pid, uid):
        return {"error": f"not authorized by polkit ({ACTION_CREATE})"}
    try:
        return {"snapshot": create(description)}
    except snapshot.SnapshotError as exc:
        return {"error": str(exc)}


def serve(sock: socket.socket, handler=handle) -> dict:
    """Answer one request on a connected socket; returns the reply."""
    pid, uid, _ = peer_credentials(sock)
    raw = sock.makefile("rb").readline(MAX_REQUEST)
    op = None
    try:
        request = json.loads(raw)
        if not isinstance(request, dict):
            raise ValueError
        op = request.get("op")
    except ValueError:
        reply = {"error": "expected one JSON object"}
    else:
        reply = handler(request, pid, uid)
    result = f"error: {reply['error']}" if "error" in reply else reply["snapshot"]["id"]
    # The unit sends stderr to the journal: journalctl -u 'ai-snapshot@*'
    print(f"ai-snapshotd: pid={pid} uid={uid} op={op} result={result}", file=sys.stderr)
    sock.sendall((json.dumps(reply) + "\n").encode())
    return reply


def main() -> int:
    sock = socket.socket(fileno=sys.stdin.fileno())  # systemd: Accept=yes, StandardInput=socket
    try:
        serve(sock)
    finally:
        sock.detach()
    return 0


def request(op: dict, path: str = "/run/ai-snapshot.sock", timeout: float = 120) -> dict:
    """Client side, used by the MCP server: send one request, read the reply."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(path)
        except OSError as exc:
            raise snapshot.SnapshotError(
                f"cannot reach the snapshot helper at {path} ({exc}). "
                "Is ai-snapshot.socket enabled?") from None
        s.sendall((json.dumps(op) + "\n").encode())
        line = s.makefile("rb").readline()
    if not line:
        raise snapshot.SnapshotError("the snapshot helper closed the connection without answering")
    reply = json.loads(line)
    if "error" in reply:
        raise snapshot.SnapshotError(reply["error"])
    return reply


if __name__ == "__main__":
    sys.exit(main())
