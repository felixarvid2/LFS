"""ai-historyd: shows people their own files as they were, from the hourly
snapshots of /home (backup.py). The file manager Stowfold uses it for
"Earlier versions".

/.snapshots/home is root-only (0700), so that nothing can get around the
ProtectHome= of the agent's services through a copy of /home. That stays so.
Started by systemd for each connection to /run/ai-history.sock
(ai-history.socket, Accept=yes) as root, this program

  1. asks the kernel who is calling (SO_PEERCRED): a person (uid 1000 and up)
     with a home directory under /home. Never "ai" or another system user
  2. finds the snapshots, and then becomes that user for good (setresuid)
  3. opens the user's home directory in each snapshot, as the user and
     without following symbolic links, for reading
  4. sends one JSON line, and the open directories with it (SCM_RIGHTS):

        {"home": "/home/me", "snapshots": [{"id": ..., "time": ...}, ...]}

     newest first, one directory for each, in the same order

It reads nothing from the caller, so there is nothing to get wrong in a
request. What the caller can do with the directories is what the kernel lets
that user do: the snapshots are read-only, and other people's files are as
closed as they were. The directory above the snapshots cannot be passed
through, up or down, since only root may search it.
"""

from __future__ import annotations

import json
import os
import pwd
import socket
import sys
from pathlib import Path

from . import backup, snapshot
from .snapshotd import peer_credentials

FIRST_UID, LAST_UID = 1000, 60000     # people, as in LFS's login.defs
AGENT = "ai"
MAX_SNAPSHOTS = 200                   # the kernel passes at most 253 at once


class HistoryError(Exception):
    pass


def person(uid: int, home: str = backup.HOME, getpwuid=pwd.getpwuid) -> pwd.struct_passwd:
    """The account, if it is a person's with a home under /home."""
    try:
        pw = getpwuid(uid)
    except KeyError:
        raise HistoryError(f"uid {uid} is not a user here") from None
    if not FIRST_UID <= uid <= LAST_UID or pw.pw_name == AGENT:
        raise HistoryError(f"{pw.pw_name} is not a person's account")
    _relative(pw.pw_dir, home)
    return pw


def _relative(directory: str, home: str) -> tuple[str, ...]:
    parts = Path(directory).parts
    top = Path(home).parts
    if parts[:len(top)] != top or len(parts) == len(top) or ".." in parts:
        raise HistoryError(f"{directory} is not under {home}, so it is not in the snapshots")
    return parts[len(top):]


def tops(snapdir: Path = snapshot.SNAPSHOT_DIR) -> list[tuple[dict, int]]:
    """Every snapshot of /home, newest first, with a handle on it that gives
    no right to read anything (O_PATH). Needs root."""
    out = []
    for info in reversed(backup.list_home(snapdir)):
        try:
            fd = os.open(info["path"], os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            continue        # pruned meanwhile
        out.append((info, fd))
        if len(out) == MAX_SNAPSHOTS:
            break
    return out


def become(pw: pwd.struct_passwd) -> None:
    """This process is the user from now on, and cannot go back."""
    os.setgroups(os.getgrouplist(pw.pw_name, pw.pw_gid))
    os.setresgid(pw.pw_gid, pw.pw_gid, pw.pw_gid)
    os.setresuid(pw.pw_uid, pw.pw_uid, pw.pw_uid)


def open_home(top: int, parts: tuple[str, ...], uid: int) -> int | None:
    """The user's home directory in a snapshot; None if there was none then."""
    fd = os.dup(top)
    try:
        for part in parts:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        if os.fstat(fd).st_uid == uid:
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def collect(pw: pwd.struct_passwd, snaps: list[tuple[dict, int]],
            home: str = backup.HOME) -> tuple[dict, list[int]]:
    """The answer and its open directories. Run as the user."""
    parts = _relative(pw.pw_dir, home)
    listed, fds = [], []
    for info, top in snaps:
        fd = open_home(top, parts, pw.pw_uid)
        os.close(top)
        if fd is not None:
            listed.append({"id": info["id"], "time": info["created"]})
            fds.append(fd)
    return {"home": pw.pw_dir, "snapshots": listed}, fds


def serve(sock: socket.socket, snapdir: Path = snapshot.SNAPSHOT_DIR,
          home: str = backup.HOME, getpwuid=pwd.getpwuid, drop=become) -> dict:
    _, uid, _ = peer_credentials(sock)
    fds: list[int] = []
    try:
        pw = person(uid, home, getpwuid)
        snaps = tops(snapdir)
        drop(pw)
        reply, fds = collect(pw, snaps, home)
    except (HistoryError, OSError) as exc:
        # An OSError can name a path of the system's: only its kind is told.
        reply = {"error": str(exc) if isinstance(exc, HistoryError)
                 else f"the snapshots cannot be read: {exc.strerror}"}
    # The unit sends stderr to the journal: journalctl -u 'ai-history@*'
    print(f"ai-historyd: uid={uid} "
          + (f"error: {reply['error']}" if "error" in reply else f"snapshots={len(fds)}"),
          file=sys.stderr)
    data = (json.dumps(reply) + "\n").encode()
    try:
        sent = socket.send_fds(sock, [data], fds) if fds else sock.send(data)
        if sent < len(data):        # sendall() makes a call for nothing as well
            sock.sendall(data[sent:])
    except (BrokenPipeError, ConnectionResetError):
        pass    # The caller has gone. Not a failure of this unit
    for fd in fds:
        os.close(fd)
    return reply


def main() -> int:
    sock = socket.socket(fileno=sys.stdin.fileno())  # systemd: Accept=yes, StandardInput=socket
    try:
        serve(sock)
    finally:
        sock.detach()
    return 0


if __name__ == "__main__":
    sys.exit(main())
