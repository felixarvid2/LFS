"""btrfs snapshots of the root file system.

Layout (docs/bygglista.md): the btrfs volume's top level holds the
subvolumes @ (mounted at /), @home (/home) and @snapshots (/.snapshots).
Each snapshot is

    /.snapshots/<id>/snapshot     read-only snapshot of /
    /.snapshots/<id>/info.json    id, time, description, who made it, kernel

Keeping @snapshots beside @ instead of inside it means a rollback (replacing
@) leaves every snapshot in place. /home and /boot/efi are not included, and
neither are subvolumes nested inside @, such as /var/lib/flatpak: a snapshot
holds an empty directory where they were, and a rollback carries the current
ones over into the new @.

Creating, deleting and rolling back need root. The agent never calls this
directly: it asks ai-snapshotd (snapshotd.py), which may only create.
Listing and comparing work as any user who can read /.snapshots.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

SNAPSHOT_DIR = Path("/.snapshots")
ID_RE = re.compile(r"^\d{8}-\d{6}(-\d{1,2})?$")
MAX_DESCRIPTION = 200
AGENT_KEEP = 10           # the agent's own snapshots kept; older ones are pruned
AGENT_MIN_INTERVAL = 60   # seconds between two snapshots by the agent
LPKG_KEEP = 20            # lpkg's own snapshots (one before each install/remove)
MAX_SCAN = 200_000        # entries per side in changes(): pick a narrower path


class SnapshotError(Exception):
    pass


def _btrfs(*args: str) -> str:
    try:
        proc = subprocess.run(["btrfs", *args], capture_output=True, text=True, check=False,
                              env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C"})
    except FileNotFoundError as exc:
        raise SnapshotError("btrfs is not installed (btrfs-progs)") from exc
    if proc.returncode != 0:
        raise SnapshotError(f"btrfs {args[0]} {args[1]} failed: {proc.stderr.strip()}")
    return proc.stdout


def clean_description(text: str) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text or "").strip()
    return text[:MAX_DESCRIPTION]


def check_id(snap_id: str) -> str:
    if not ID_RE.match(snap_id or ""):
        raise SnapshotError(f"invalid snapshot id: {snap_id!r}")
    return snap_id


@dataclass
class Mount:
    mountpoint: str
    root: str      # path of the mounted subvolume inside the volume, e.g. /@
    fstype: str
    source: str


def mounts(mountinfo: Path = Path("/proc/self/mountinfo")) -> dict[str, Mount]:
    """Mount points by path, from mountinfo (the last mount wins)."""
    out = {}
    for line in mountinfo.read_text().splitlines():
        left, _, right = line.partition(" - ")
        fields, rfields = left.split(), right.split()
        if len(fields) < 5 or len(rfields) < 2:
            continue
        unescape = lambda s: re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1), 8)), s)  # noqa: E731
        mp = unescape(fields[4])
        out[mp] = Mount(mp, unescape(fields[3]), rfields[0], unescape(rfields[1]))
    return out


# Directories that should be subvolumes nested in @ (docs/bygglista.md, phase
# 0), so that snapshots of / leave them out and a rollback carries them over.
NESTED = ("var/log", "var/cache")
BTRFS_SUBVOLUME_INODE = 256       # the root directory of every btrfs subvolume


def missing_nested(root: str = "/", names: tuple[str, ...] = NESTED) -> list[str]:
    """The NESTED directories under root that are plain directories rather
    than subvolumes of their own. Needs no privileges."""
    out = []
    try:
        root_dev = Path(root).stat().st_dev
    except OSError:
        return out
    for name in names:
        p = Path(root) / name
        try:
            st = p.lstat()
        except OSError:
            continue
        # another subvolume or a separate mount has its own st_dev
        if stat.S_ISDIR(st.st_mode) and st.st_dev == root_dev and st.st_ino != BTRFS_SUBVOLUME_INODE:
            out.append("/" + name)
    return out


def check_layout(root: str = "/", snapdir: Path = SNAPSHOT_DIR,
                 mountinfo: Path = Path("/proc/self/mountinfo")) -> tuple[Mount, Mount]:
    """The mounts of / and /.snapshots, if they follow the layout above."""
    m = mounts(mountinfo)
    r, s = m.get(root), m.get(str(snapdir))
    if r is None or r.fstype != "btrfs":
        raise SnapshotError(f"{root} is not a btrfs file system")
    if s is None or s.fstype != "btrfs" or s.source != r.source:
        raise SnapshotError(
            f"{snapdir} is not mounted. Add to /etc/fstab and mount it:\n"
            f"  UUID=<root-uuid> {snapdir} btrfs subvol=@snapshots,noatime,compress=zstd 0 0")
    if s.root.startswith(r.root.rstrip("/") + "/"):
        raise SnapshotError(f"{snapdir} lies inside {r.root}: a rollback would lose it. "
                            "Use a top-level subvolume such as @snapshots")
    return r, s


def _now() -> _dt.datetime:
    return _dt.datetime.now().astimezone()


def _read_info(d: Path) -> dict | None:
    try:
        info = json.loads((d / "info.json").read_text())
    except (OSError, ValueError):
        return None
    info["id"] = d.name
    info["path"] = str(d / "snapshot")
    return info


def list_snapshots(snapdir: Path = SNAPSHOT_DIR) -> list[dict]:
    """All snapshots with their info, oldest first."""
    if not snapdir.is_dir():
        return []
    infos = [_read_info(d) for d in snapdir.iterdir() if ID_RE.match(d.name) and d.is_dir()]
    return sorted((i for i in infos if i), key=lambda i: i["id"])


def get(snap_id: str, snapdir: Path = SNAPSHOT_DIR) -> dict:
    info = _read_info(snapdir / check_id(snap_id))
    if info is None:
        raise SnapshotError(f"no snapshot {snap_id} (see list)")
    return info


def create(description: str, created_by: str, root: str = "/",
           snapdir: Path = SNAPSHOT_DIR) -> dict:
    """Take a read-only snapshot of root. Needs root privileges."""
    stamp = _now()
    base = stamp.strftime("%Y%m%d-%H%M%S")
    snap_id, n = base, 1
    while True:     # mkdir, not exists(): ai-backup may take one in the same second
        d = snapdir / snap_id
        try:
            d.mkdir(mode=0o755)
            break
        except FileExistsError:
            snap_id, n = f"{base}-{n}", n + 1
    try:
        _btrfs("subvolume", "snapshot", "-r", root, str(d / "snapshot"))
    except SnapshotError:
        d.rmdir()
        raise
    info = {"created": stamp.isoformat(timespec="seconds"),
            "description": clean_description(description),
            "created_by": created_by, "kernel": os.uname().release}
    tmp = d / "info.json.tmp"
    tmp.write_text(json.dumps(info, indent=1) + "\n")
    tmp.chmod(0o644)
    tmp.rename(d / "info.json")
    return get(snap_id, snapdir)


def delete(snap_id: str, snapdir: Path = SNAPSHOT_DIR) -> None:
    """Delete a snapshot. Needs root privileges."""
    d = snapdir / check_id(snap_id)
    if not d.is_dir():
        raise SnapshotError(f"no snapshot {snap_id}")
    if (d / "snapshot").exists():
        _btrfs("subvolume", "delete", str(d / "snapshot"))
    shutil.rmtree(d)


def create_pruned(description: str, created_by: str, keep: int,
                  min_interval: int = 0, snapdir: Path = SNAPSHOT_DIR, root: str = "/",
                  mountinfo: Path = Path("/proc/self/mountinfo")) -> dict:
    """Create a snapshot marked `created_by` and delete that creator's
    snapshots beyond the `keep` newest. Snapshots by anyone else are never
    touched. With `min_interval`, refuse if the creator's last snapshot is
    younger than that many seconds."""
    check_layout(root, snapdir, mountinfo)
    mine = [s for s in list_snapshots(snapdir) if s.get("created_by") == created_by]
    if mine and min_interval > 0:
        last = _dt.datetime.fromisoformat(mine[-1]["created"])
        age = (_now() - last).total_seconds()
        if 0 <= age < min_interval:
            raise SnapshotError(f"{created_by} took a snapshot {int(age)} s ago "
                                f"({mine[-1]['id']}); wait {min_interval} s between snapshots")
    info = create(description, created_by, root, snapdir)
    mine.append(info)
    for old in mine[:-keep] if keep > 0 else []:
        delete(old["id"], snapdir)
    return info


def agent_create(description: str, snapdir: Path = SNAPSHOT_DIR, root: str = "/",
                 keep: int = AGENT_KEEP, min_interval: int = AGENT_MIN_INTERVAL,
                 mountinfo: Path = Path("/proc/self/mountinfo")) -> dict:
    """What the agent may do: create, at most once a minute, keeping only
    its own `keep` newest snapshots. Snapshots made by people are never
    touched."""
    return create_pruned(description, "agent", keep, min_interval, snapdir, root, mountinfo)


def agent_before_change(description: str, snapdir: Path = SNAPSHOT_DIR, root: str = "/",
                        mountinfo: Path = Path("/proc/self/mountinfo")) -> dict:
    """A snapshot from before a change the agent makes: a new one, or the
    agent's newest if it is younger than AGENT_MIN_INTERVAL (that one is from
    before this change too, so several quick changes share it)."""
    check_layout(root, snapdir, mountinfo)
    mine = [s for s in list_snapshots(snapdir) if s.get("created_by") == "agent"]
    if mine:
        age = (_now() - _dt.datetime.fromisoformat(mine[-1]["created"])).total_seconds()
        if 0 <= age < AGENT_MIN_INTERVAL:
            return mine[-1]
    return agent_create(description, snapdir, root, mountinfo=mountinfo)


def _skipped(path: str, patterns: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p.rstrip("/") + "/") or
               ("*" in p and (fnmatch.fnmatch(path, p) or fnmatch.fnmatch(path, p + "/*")))
               for p in patterns)


def _scan(top: Path, shown_prefix: str, skip: tuple[str, ...],
          unreadable: set[str]) -> dict[str, tuple[int, int, int]]:
    """{shown path: (file type, size, mtime)} for everything under top.
    Stays on top's file system: another subvolume or mount (/var/lib/flatpak,
    /home, /proc) is listed but not entered, since a snapshot of @ has only
    an empty directory there."""
    entries: dict[str, tuple[int, int, int]] = {}
    try:
        dev = top.stat().st_dev
    except OSError:
        dev = None

    def onerror(err: OSError) -> None:
        if err.filename:
            sub = str(Path(err.filename).relative_to(top))
            unreadable.add(shown_prefix if sub == "." else shown_prefix.rstrip("/") + "/" + sub)

    for dirpath, dirnames, filenames in os.walk(top, onerror=onerror):
        here = Path(dirpath)
        walk_into = []
        for name in dirnames + filenames:
            p = here / name
            shown = shown_prefix.rstrip("/") + "/" + str(p.relative_to(top))
            if _skipped(shown, skip):
                continue
            try:
                st = p.lstat()
            except OSError:
                continue
            entries[shown] = (stat.S_IFMT(st.st_mode), st.st_size, st.st_mtime_ns)
            if len(entries) > MAX_SCAN:
                raise SnapshotError(f"more than {MAX_SCAN} files under {shown_prefix}: "
                                    "compare a narrower path, e.g. /etc or /usr/lib/systemd")
            if stat.S_ISDIR(st.st_mode) and st.st_dev == dev:
                walk_into.append(name)
        dirnames[:] = [d for d in dirnames if d in walk_into]
    return entries


def changes(snap_id: str, path: str = "/etc", snapdir: Path = SNAPSHOT_DIR,
            root: Path = Path("/"), skip: tuple[str, ...] = (), limit: int = 200) -> dict:
    """Files under `path` that were added, removed or changed since the
    snapshot. Compares type, size and modification time (a snapshot keeps
    them), never content. Unreadable directories are skipped and listed."""
    info = get(snap_id, snapdir)
    rel = Path(os.path.normpath("/" + path.lstrip("/"))).relative_to("/")  # ".." cannot escape
    shown = "/" + str(rel) if str(rel) != "." else "/"
    unreadable: set[str] = set()
    old = _scan(Path(info["path"]) / rel, shown, skip, unreadable)
    new = _scan(root / rel, shown, skip, unreadable)
    result: dict = {"snapshot": snap_id, "path": shown, "added": [], "removed": [],
                    "changed": [], "unreadable": sorted(unreadable)}
    count = 0
    for name in sorted(old.keys() | new.keys()):
        if name not in old:
            kind = "added"
        elif name not in new:
            kind = "removed"
        elif old[name][0] != new[name][0]:
            kind = "changed"                       # e.g. a file became a symlink
        elif stat.S_ISDIR(old[name][0]) or old[name] == new[name]:
            continue                               # directory mtimes are just noise
        else:
            kind = "changed"
        count += 1
        if count <= limit:
            result[kind].append(name)
    if count > limit:
        result["truncated_total"] = count
    return result


def _nested(top: Path, path: str) -> list[str]:
    """Subvolumes directly inside the subvolume at top/path, as paths from the
    top level (btrfs subvolume list -o prints them that way). The output is
    parsed text, so a name with a newline can fake a line: _carry_nested
    checks every path before using it."""
    out = []
    for line in _btrfs("subvolume", "list", "-o", str(top / path)).splitlines():
        if " path " not in line:
            continue
        p = line.split(" path ", 1)[1].removeprefix("<FS_TREE>/")
        if p.startswith(path.rstrip("/") + "/"):
            out.append(p)
    return out


def _root_only(p: Path) -> bool:
    """p is a real directory (not a symlink) that only root can change: owned
    by root and not writable by group or others. Nobody else can then rename
    it or swap in a symlink."""
    try:
        st = p.lstat()
    except OSError:
        return False
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == 0
            and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def _carry_nested(top: Path, old: str, new: str) -> tuple[list[str], list[str]]:
    """Give the new root a writable snapshot of each subvolume nested in the
    old one (and of theirs, recursively), in place of the empty directory a
    snapshot leaves there. The old root keeps its own, so nothing changes in
    the running system. Returns (carried, skipped), as paths inside the root.

    The old root is the running /, which every user can change. So a
    subvolume is only carried when it and every directory on the way to it
    are root's alone (as /var/log, /var/cache and /var/lib/flatpak are), and
    it is not read-only. The new root is reachable only through the 0700
    mount point rollback() uses, so nobody can change it meanwhile; symlinks
    on the way there are refused all the same."""
    carried, skipped = [], []
    for sub in _nested(top, old):
        rel = sub[len(old) + 1:]
        parts = Path(rel).parts
        if not parts or ".." in parts:
            continue
        src = top / sub
        src_way = [top / old / Path(*parts[:i]) for i in range(1, len(parts) + 1)]
        dest = top / new / rel
        dest_way = [top / new / Path(*parts[:i]) for i in range(1, len(parts) + 1)]
        try:
            ok = (all(_root_only(p) for p in src_way)
                  and src.lstat().st_ino == BTRFS_SUBVOLUME_INODE
                  and "ro=true" not in _btrfs("property", "get", "-ts", str(src), "ro")
                  and not any(p.is_symlink() for p in dest_way)
                  and not (dest.exists() and (not dest.is_dir() or any(dest.iterdir()))))
            if ok:
                if dest.exists():
                    dest.rmdir()
                dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                _btrfs("subvolume", "snapshot", str(src), str(dest))
        except (OSError, SnapshotError):
            ok = False
        if not ok:
            skipped.append("/" + rel)
            continue
        carried.append("/" + rel)
        c, s = _carry_nested(top, sub, f"{new}/{rel}")
        carried += ["/" + rel + x for x in c]
        skipped += ["/" + rel + x for x in s]
    return carried, skipped


def _delete_tree(top: Path, name: str, nested: list[str]) -> None:
    """Remove a half-made new root: the subvolumes carried into it, deepest
    first, then the root itself."""
    for rel in sorted(nested, key=lambda p: p.count("/"), reverse=True):
        subprocess.run(["btrfs", "subvolume", "delete", str(top / name / rel.lstrip("/"))],
                       capture_output=True, check=False)
    subprocess.run(["btrfs", "subvolume", "delete", str(top / name)],
                   capture_output=True, check=False)


def rollback(snap_id: str, snapdir: Path = SNAPSHOT_DIR, root: str = "/",
             mountinfo: Path = Path("/proc/self/mountinfo")) -> dict:
    """Make the snapshot the root file system from the next boot. Needs root.

    On the volume's top level: a writable snapshot of the snapshot becomes
    the new @, and the current @ is renamed @.pre-rollback-<time>, so the
    rollback itself can be undone the same way. Subvolumes nested in @
    (/var/lib/flatpak, /var/log, /var/cache) are not part of a snapshot: the
    new @ gets a writable snapshot of the current ones. Nothing changes in the
    running system until the reboot, and on any error nothing is left behind."""
    info = get(snap_id, snapdir)
    r, s = check_layout(root, snapdir, mountinfo)
    root_name = r.root.strip("/")
    snaps_name = s.root.strip("/")
    if not root_name or "/" in root_name:
        raise SnapshotError(f"/ is mounted from {r.root!r}; expected a top-level subvolume like /@")
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    old_name = f"{root_name}.pre-rollback-{stamp}"
    new_name = f"{root_name}.rollback-{stamp}"
    # The top level's own root directory is 0755 once mounted, so mount it
    # inside a 0700 directory: nobody but root can reach the new root.
    with tempfile.TemporaryDirectory(prefix="ai-snapshot-") as private:
        top = Path(private) / "top"
        top.mkdir(mode=0o700)
        subprocess.run(["mount", "-o", "subvolid=5", r.source, str(top)], check=True)
        carried: list[str] = []
        made = False
        try:
            src = top / snaps_name / snap_id / "snapshot"
            if not src.is_dir():
                raise SnapshotError(f"{src} not found on the top level")
            _btrfs("subvolume", "snapshot", str(src), str(top / new_name))
            made = True
            carried, skipped = _carry_nested(top, root_name, new_name)
            os.rename(top / root_name, top / old_name)
            try:
                os.rename(top / new_name, top / root_name)
            except OSError:
                os.rename(top / old_name, top / root_name)
                raise
            made = False
        except OSError as exc:
            raise SnapshotError(f"rollback failed, nothing changed: {exc}") from exc
        finally:
            if made:
                _delete_tree(top, new_name, carried)
            subprocess.run(["umount", str(top)], check=False)
    return {"rolled_back_to": snap_id, "description": info.get("description"),
            "previous_root": old_name, "carried_over": carried,
            "not_carried_over": skipped, "reboot_required": True}
