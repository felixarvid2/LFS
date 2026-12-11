"""Snapshots of /home, and backups of / and /home to an external disk.

Snapshots of / (snapshot.py) protect the system from bad changes. They do
not protect your files, and nothing on the laptop's own disk survives the
disk. This adds both:

Home snapshots. ai-home-snapshot.timer takes a read-only snapshot of /home
every hour, in /.snapshots/home/<id>/snapshot (same @snapshots subvolume).
Kept: one per hour for a day, one per day for a week, one per week for a
month. Nested subvolumes (make ~/.cache one) are not included.
/.snapshots/home is root-only (0700): the agent's services hide /home with
ProtectHome=, and a readable copy of it would undo that.

Backups. A btrfs file system labelled "ai-backup" (an external disk,
ideally LUKS-encrypted) gets a copy of / and /home with btrfs send/receive:
in full the first time, then only what changed. ai-backup.service runs when
the disk is plugged in (udev) and once a day if it is attached
(ai-backup.timer). Only the disk enrolled with `ai-backup enroll` (its file
system UUID) is used: any stick can carry the label. The service mounts it
itself (nosymfollow, nosuid, nodev, noexec) and refuses while it is mounted
anywhere else, and every path on it must be free of symlinks: whoever can
write to the disk must not steer root's deletes and receives. On the disk:

    <host>/root/<id>/snapshot   <host>/root/<id>/info.json
    <host>/home/<id>/snapshot   <host>/home/<id>/info.json

info.json is written last: a copy without one is incomplete and removed.
Kept on the disk: one per day for two weeks, one per week for two months,
one per month for a year. The newest backup snapshot of / and of /home stays
on the laptop as the parent of the next incremental send.

/var/lib/ai-backup/state.json (readable by everyone, no file names) says
when the last snapshot and backup were made, for the health check, the
agent's backup_status tool and `ai-backup status`.

    ai-backup [status]           the last home snapshot and backup
    sudo ai-backup enroll        use the attached disk labelled ai-backup
    sudo ai-backup list          home snapshots (and backups, if the disk is attached)
    sudo ai-backup restore ID PATH
                                 copy PATH from a home snapshot next to it
    sudo ai-backup snapshot-home a home snapshot now (the timer's job)
    sudo ai-backup run           a backup now, if the disk is attached
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from . import snapshot
from .snapshot import SnapshotError

SNAPSHOT_DIR = snapshot.SNAPSHOT_DIR
HOME = "/home"
LABEL = os.environ.get("AI_BACKUP_LABEL", "ai-backup")
BY_LABEL = Path("/dev/disk/by-label")
BY_UUID = Path("/dev/disk/by-uuid")
MOUNT = Path("/run/ai-backup/disk")
LOCKS = {"home": Path("/run/ai-backup/home.lock"), "backup": Path("/run/ai-backup/backup.lock")}
STATE = Path(os.environ.get("AI_BACKUP_STATE", "/var/lib/ai-backup/state.json"))
ENROLLED = Path(os.environ.get("AI_BACKUP_DISK", "/var/lib/ai-backup/disk.json"))
MOUNT_OPTIONS = "noatime,compress=zstd,nosymfollow,nosuid,nodev,noexec"
MOUNTINFO = Path("/proc/self/mountinfo")

# (hourly, daily, weekly, monthly) buckets kept
HOME_KEEP = (24, 7, 4, 0)
DISK_KEEP = (0, 14, 8, 12)
TIMER, BACKUP = "timer", "backup"     # created_by of the two kinds of snapshot
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C"}


class BackupError(Exception):
    pass


# -- which snapshots to keep ------------------------------------------------------

def _buckets(t: _dt.datetime) -> tuple:
    y, w, _ = t.isocalendar()
    return (t.strftime("%Y%m%d%H"), t.strftime("%Y%m%d"), (y, w), t.strftime("%Y%m"))


def retention(items: list[tuple[str, _dt.datetime]], keep: tuple[int, int, int, int]) -> set[str]:
    """The ids to keep: the newest in each of the last keep[0] hours, keep[1]
    days, keep[2] weeks and keep[3] months that have a snapshot (as borg
    prune and snapper count). The newest of all is always kept."""
    ordered = sorted(items, key=lambda i: (i[1], i[0]), reverse=True)   # id: same second
    kept = {ordered[0][0]} if ordered else set()
    for level, count in enumerate(keep):
        seen: set = set()
        for ident, t in ordered:
            if len(seen) >= count:
                break
            bucket = _buckets(t)[level]
            if bucket not in seen:
                seen.add(bucket)
                kept.add(ident)
    return kept


def _created(info: dict) -> _dt.datetime:
    return _dt.datetime.fromisoformat(info["created"])


# -- home snapshots ----------------------------------------------------------------

def home_dir(snapdir: Path = SNAPSHOT_DIR) -> Path:
    return snapdir / "home"


def check_home(home: str = HOME, snapdir: Path = SNAPSHOT_DIR,
               mountinfo: Path = MOUNTINFO) -> None:
    """/home must be its own btrfs subvolume on the same file system as
    /.snapshots (the layout in docs/bygglista.md)."""
    m = snapshot.mounts(mountinfo)
    h, s = m.get(home), m.get(str(snapdir))
    if h is None or h.fstype != "btrfs":
        raise BackupError(f"{home} is not a btrfs subvolume of its own "
                          "(fstab: UUID=<root-uuid> /home btrfs subvol=@home,noatime,compress=zstd 0 0)")
    if s is None or s.fstype != "btrfs" or s.source != h.source:
        raise BackupError(f"{snapdir} is not mounted from the same btrfs file system as {home}")


def _ensure_home_dir(snapdir: Path) -> Path:
    d = home_dir(snapdir)
    d.mkdir(mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)        # whatever made it: home snapshots are root's
    return d


def list_home(snapdir: Path = SNAPSHOT_DIR) -> list[dict]:
    return snapshot.list_snapshots(home_dir(snapdir))


def snapshot_home(snapdir: Path = SNAPSHOT_DIR, home: str = HOME,
                  keep: tuple[int, int, int, int] = HOME_KEEP,
                  mountinfo: Path = MOUNTINFO, state: Path | None = None) -> dict:
    """A read-only snapshot of /home, then the timer's old ones pruned."""
    check_home(home, snapdir, mountinfo)
    d = _ensure_home_dir(snapdir)
    info = snapshot.create("hourly snapshot of /home", TIMER, home, d)
    mine = [(s["id"], _created(s)) for s in list_home(snapdir) if s.get("created_by") == TIMER]
    kept = retention(mine, keep)
    deleted = [ident for ident, _ in mine if ident not in kept]
    for ident in deleted:
        snapshot.delete(ident, d)
    update_state({"home_snapshot": {"time": info["created"], "id": info["id"],
                                    "count": len(mine) - len(deleted)}}, state)
    return {"created": info["id"], "deleted": deleted}


def _open_dir(path: Path) -> int:
    """A directory fd, opened one component at a time without following a
    symlink: the user owns the directories under /home and may swap one for
    a link at any moment, so root must not resolve the path twice."""
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
    except OSError:
        os.close(fd)
        raise
    return fd


def restore(snap_id: str, path: str, snapdir: Path = SNAPSHOT_DIR, home: str = HOME) -> Path:
    """Copy a file or directory under /home from a home snapshot to
    <path>.restored-<id> next to the original, owners and modes kept.
    Nothing existing is overwritten. The copy is made as root in a root-only
    directory in /home, then renamed into a directory opened without
    following symlinks: no symlink the user puts on the way (before or
    during) sends root's write anywhere else."""
    info = snapshot.get(snap_id, home_dir(snapdir))
    target = Path(os.path.abspath(path))
    try:
        rel = target.relative_to(home)
    except ValueError:
        raise BackupError(f"{path} is not under {home}") from None
    top = Path(info["path"]).resolve()
    source = top / rel
    # The directories on the way must not lead out of the snapshot through a
    # symlink. PATH itself may be one: it is copied as a link.
    parent = os.path.realpath(source.parent)
    if parent != str(top) and not parent.startswith(str(top) + os.sep):
        raise BackupError(f"{path} leads out of the snapshot (a symlink)")
    if not os.path.lexists(source):
        raise BackupError(f"{path} is not in snapshot {snap_id}")
    dest = target.with_name(f"{target.name}.restored-{snap_id}")
    if not os.path.isdir(dest.parent):
        raise BackupError(f"{dest.parent} does not exist: restore the directory above it")
    if os.path.realpath(dest.parent) != str(dest.parent):
        raise BackupError(f"{dest.parent} goes through a symlink: give the real path "
                          f"({os.path.realpath(dest.parent)})")
    try:
        pfd = _open_dir(dest.parent)
    except OSError as exc:
        raise BackupError(f"{dest.parent} cannot be opened safely: {exc.strerror}") from None
    try:
        if _exists_at(dest.name, pfd):
            raise BackupError(f"{dest} exists already")
        stage = Path(tempfile.mkdtemp(prefix=".ai-restore-", dir=home))  # root's, 0700
        try:
            proc = subprocess.run(["cp", "-a", "--reflink=auto", "--no-dereference", "--",
                                   str(source), str(stage / "copy")],
                                  capture_output=True, text=True, env=ENV)
            if proc.returncode != 0:
                raise BackupError(f"copy failed: {proc.stderr.strip()}")
            if _exists_at(dest.name, pfd):
                raise BackupError(f"{dest} exists already")
            try:
                os.rename(stage / "copy", dest.name, dst_dir_fd=pfd)
            except OSError as exc:
                raise BackupError(f"moving the copy into {dest.parent} failed: {exc.strerror}"
                                  + (" (a subvolume of its own?)" if exc.errno == 18 else "")
                                  ) from None
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    finally:
        os.close(pfd)
    return dest


def _exists_at(name: str, dir_fd: int) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True


# -- the backup disk ---------------------------------------------------------------

def disk(label: str = LABEL, by_label: Path = BY_LABEL) -> Path | None:
    """The block device of the backup file system, if attached."""
    link = by_label / label
    return Path(os.path.realpath(link)) if link.exists() else None


def fs_uuid(device: Path, by_uuid: Path = BY_UUID) -> str | None:
    """The file system UUID of a block device, from udev's by-uuid links."""
    for link in by_uuid.iterdir() if by_uuid.is_dir() else []:
        if os.path.realpath(link) == str(device):
            return link.name
    return None


def enrolled(path: Path | None = None) -> dict | None:
    try:
        data = json.loads((path or ENROLLED).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("uuid") else None


def enroll(label: str = LABEL, by_label: Path = BY_LABEL, by_uuid: Path = BY_UUID,
           path: Path | None = None) -> dict:
    """Make the attached disk labelled ai-backup the backup disk."""
    device = disk(label, by_label)
    if device is None:
        raise BackupError(f"no disk with the label {label} is attached (and unlocked)")
    uuid = fs_uuid(device, by_uuid)
    if uuid is None:
        raise BackupError(f"{device} has no file system UUID in {by_uuid}")
    info = {"uuid": uuid, "label": label, "encrypted": encrypted(device),
            "enrolled": snapshot._now().isoformat(timespec="seconds")}
    path = path or ENROLLED
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(info, indent=1) + "\n")
    tmp.chmod(0o644)
    tmp.rename(path)
    return info


def encrypted(device: Path, sys_block: Path = Path("/sys/class/block")) -> bool:
    """Whether the device is an opened LUKS volume (dm-crypt)."""
    try:
        return (sys_block / device.name / "dm/uuid").read_text().startswith("CRYPT-")
    except OSError:
        return False


def mounted_at(device: Path, mountinfo: Path = MOUNTINFO) -> list[Path]:
    """Every place the device is mounted (any subvolume, any options)."""
    out = []
    for line in mountinfo.read_text().splitlines():
        left, _, right = line.partition(" - ")
        fields, rfields = left.split(), right.split()
        if len(fields) < 5 or len(rfields) < 2:
            continue
        if os.path.realpath(rfields[1]) == str(device):
            out.append(Path(fields[4].replace("\\040", " ")))
    return out


def _plain(path: Path, top: Path) -> Path:
    """path, if it is under top and no part of it is a symlink. btrfs-progs
    resolves symlinks itself (realpath), even on a nosymfollow mount, so
    this is checked before every path on the disk is handed to it."""
    real = os.path.realpath(path)
    if real != str(path) or not (real == str(top) or real.startswith(str(top) + os.sep)):
        raise BackupError(f"{path} on the backup disk is a symlink or leads out of it: "
                          "refusing to touch it (has someone else written to the disk?)")
    return path


def _disk_delete(d: Path, top: Path) -> None:
    """Delete one backup (or an incomplete one) on the disk."""
    _plain(d, top)
    if os.path.lexists(d / "snapshot"):
        _plain(d / "snapshot", top)
        _run(["btrfs", "subvolume", "delete", str(d / "snapshot")], f"deleting {d.name}")
    shutil.rmtree(d)


def _run(argv: list[str], what: str) -> str:
    proc = subprocess.run(argv, capture_output=True, text=True, env=ENV)
    if proc.returncode != 0:
        raise BackupError(f"{what} failed: {proc.stderr.strip() or proc.returncode}")
    return proc.stdout


def host_name() -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", socket.gethostname()) or "host"


def complete(kind_dir: Path) -> list[dict]:
    """The complete backups in <disk>/<host>/<kind>, oldest first."""
    return snapshot.list_snapshots(kind_dir)


def send(source: Path, parent: Path | None, dest_dir: Path) -> None:
    """btrfs send [-p parent] source | btrfs receive dest_dir. A failed
    receive leaves a partial subvolume: it is removed. btrfs's own message
    can name a file in /home: it goes to the journal (stderr), and the error
    kept in state.json, which everyone can read, does not include it."""
    argv = ["btrfs", "send", "-q"] + (["-p", str(parent)] if parent else []) + [str(source)]
    with tempfile.TemporaryFile() as err:
        sender = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=err, env=ENV)
        receiver = subprocess.run(["btrfs", "receive", "-q", str(dest_dir)],
                                  stdin=sender.stdout, capture_output=True, text=True, env=ENV)
        sender.stdout.close()
        sender.wait()
        err.seek(0)
        send_err = err.read().decode(errors="replace").strip()
    if sender.returncode != 0 or receiver.returncode != 0:
        partial = dest_dir / source.name
        if partial.exists():
            subprocess.run(["btrfs", "subvolume", "delete", str(partial)],
                           capture_output=True, env=ENV)
        detail = send_err or receiver.stderr.strip()
        print(f"btrfs send/receive of {source}: {detail}", file=sys.stderr)
        why = ("the backup disk is full" if "No space left" in detail
               else "see journalctl -u ai-backup")
        raise BackupError(f"btrfs send/receive of {source} failed: {why}")


def _write_info(d: Path, info: dict) -> None:
    tmp = d / "info.json.tmp"
    tmp.write_text(json.dumps(info, indent=1) + "\n")
    tmp.chmod(0o644)
    tmp.rename(d / "info.json")


def _remove_incomplete(kind_dir: Path, top: Path) -> None:
    for d in kind_dir.iterdir():
        if snapshot.ID_RE.match(d.name) and not os.path.lexists(d / "info.json"):
            _disk_delete(d, top)


def back_up(kind: str, source_root: str, local_dir: Path, target: Path,
            keep: tuple[int, int, int, int] = DISK_KEEP, top: Path | None = None) -> dict:
    """One kind ("root" or "home"): snapshot it, send it (incrementally from
    the last backup snapshot that is on the disk too), prune the disk. top is
    the disk's mount point: nothing outside it is touched."""
    top = top or target.parent
    kind_dir = target / kind
    _plain(target.parent, top)
    for d in (target, kind_dir):
        if not os.path.lexists(d):
            d.mkdir(mode=0o755)
        _plain(d, top)
    _remove_incomplete(kind_dir, top)
    on_disk = {b["id"] for b in complete(kind_dir)}
    earlier = [s for s in snapshot.list_snapshots(local_dir) if s.get("created_by") == BACKUP]
    parent = next((s for s in reversed(earlier) if s["id"] in on_disk), None)

    new = snapshot.create(f"backup of {source_root} to {LABEL}", BACKUP, source_root, local_dir)
    dest = kind_dir / new["id"]
    try:
        dest.mkdir()
    except BaseException:
        snapshot.delete(new["id"], local_dir)
        raise
    try:
        send(Path(new["path"]), Path(parent["path"]) if parent else None, dest)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        snapshot.delete(new["id"], local_dir)
        raise
    _write_info(dest, {k: new[k] for k in ("created", "description", "created_by", "kernel")}
                | {"parent": parent["id"] if parent else None, "host": host_name()})
    # The new one is the next parent; the older ones are not needed here.
    for s in earlier:
        snapshot.delete(s["id"], local_dir)
    backups = complete(kind_dir)
    kept = retention([(b["id"], _created(b)) for b in backups], keep)
    pruned = []
    for b in backups:
        if b["id"] not in kept:
            _disk_delete(kind_dir / b["id"], top)
            pruned.append(b["id"])
    return {"id": new["id"], "incremental": parent is not None, "pruned": pruned}


def check_disk(device: Path, by_uuid: Path = BY_UUID, enrolled_path: Path | None = None,
               mountinfo: Path = MOUNTINFO) -> None:
    """The attached disk is the enrolled one, and nobody else has it mounted."""
    want = enrolled(enrolled_path)
    if want is None:
        raise BackupError("no backup disk is enrolled: check that the attached disk is yours, "
                          "then sudo ai-backup enroll")
    if fs_uuid(device, by_uuid) != want["uuid"]:
        raise BackupError(f"the attached disk labelled {LABEL} is not the enrolled backup disk "
                          f"(UUID {want['uuid']}): nothing was copied to it. If it is a new "
                          "backup disk: sudo ai-backup enroll")
    elsewhere = mounted_at(device, mountinfo)
    if elsewhere:
        raise BackupError(f"the backup disk is mounted at {elsewhere[0]}: unmount it (eject it "
                          "in the file manager) so that only ai-backup uses it, then plug it in "
                          "again or run sudo ai-backup run")


def _private_dir(d: Path) -> None:
    """Make d a directory only we can enter. The disk is mounted below it:
    the mount's own root (0755) hides the mount point's mode, so it is the
    parent that keeps other users away from the disk. The service gets a
    0700 RuntimeDirectory; a manual sudo ai-backup list must not create
    /run/ai-backup with the umask instead."""
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise BackupError(f"{d} is not a directory owned by us: remove it and try again")
    if st.st_mode & 0o077:
        os.chmod(d, 0o700)


def _mount(device: Path, mount: Path, readonly: bool = False) -> None:
    _private_dir(mount.parent)
    mount.mkdir(exist_ok=True, mode=0o700)
    opts = MOUNT_OPTIONS + (",ro" if readonly else "")
    _run(["mount", "-t", "btrfs", "-o", opts, str(device), str(mount)], f"mounting {device}")


def run(snapdir: Path = SNAPSHOT_DIR, root: str = "/", home: str = HOME, label: str = LABEL,
        by_label: Path = BY_LABEL, mount: Path = MOUNT, mountinfo: Path = MOUNTINFO,
        state: Path | None = None, now=None, by_uuid: Path = BY_UUID,
        enrolled_path: Path | None = None) -> dict | None:
    """Back up / and /home to the attached disk. None if it is not attached."""
    device = disk(label, by_label)
    if device is None:
        return None
    started = (now or snapshot._now)()
    point, ours = mount, False
    try:
        check_disk(device, by_uuid, enrolled_path, mountinfo)
        snapshot.check_layout(root, snapdir, mountinfo)
        _mount(device, mount)
        ours = True
        target = point / host_name()
        result = {"time": started.isoformat(timespec="seconds"), "label": label,
                  "encrypted": encrypted(device), "host": host_name()}
        result["root"] = back_up("root", root, snapdir, target, top=point)
        try:
            check_home(home, snapdir, mountinfo)
        except BackupError as exc:
            result["home"] = {"skipped": str(exc)}
        else:
            result["home"] = back_up("home", home, _ensure_home_dir(snapdir), target, top=point)
        _run(["btrfs", "filesystem", "sync", str(point)], "sync")
        usage = shutil.disk_usage(point)
        result["disk_free_gb"] = round(usage.free / 1e9, 1)
        result["seconds"] = round(((now or snapshot._now)() - started).total_seconds())
    except (BackupError, SnapshotError, OSError) as exc:
        update_state({"last_error": {"time": started.isoformat(timespec="seconds"),
                                     "error": str(exc)}}, state)
        raise BackupError(str(exc)) from exc
    finally:
        if ours:
            subprocess.run(["umount", str(mount)], capture_output=True, env=ENV)
    update_state({"last_backup": result, "last_error": None}, state)
    return result


def disk_backups(label: str = LABEL, by_label: Path = BY_LABEL, mount: Path = MOUNT,
                 by_uuid: Path = BY_UUID, enrolled_path: Path | None = None,
                 mountinfo: Path = MOUNTINFO) -> dict[str, list[dict]] | None:
    """The backups on the enrolled disk, if it is attached: mounted read-only
    for the listing, then unmounted."""
    device = disk(label, by_label)
    if device is None:
        return None
    check_disk(device, by_uuid, enrolled_path, mountinfo)
    _mount(device, mount, readonly=True)
    try:
        out = {}
        for kind in ("root", "home"):
            d = mount / host_name() / kind
            out[kind] = complete(_plain(d, mount)) if os.path.lexists(d) else []
        return out
    finally:
        subprocess.run(["umount", str(mount)], capture_output=True, env=ENV)


# -- state ------------------------------------------------------------------------

def state_path() -> Path:
    return Path(os.environ.get("AI_BACKUP_STATE", STATE))


def load_state(path: Path | None = None) -> dict:
    try:
        return json.loads((path or state_path()).read_text())
    except (OSError, ValueError):
        return {}


def update_state(changes: dict, path: Path | None = None) -> None:
    path = path or state_path()
    data = load_state(path) | changes
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".state.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def status(state: Path | None = None, label: str = LABEL, by_label: Path | None = BY_LABEL) -> dict:
    """What the health check and the agent see: times, ids, no file names.
    Without by_label (the agent's sandbox has no /dev/disk) it does not say
    whether the disk is attached."""
    data = load_state(state)
    return {"home_snapshot": data.get("home_snapshot"), "last_backup": data.get("last_backup"),
            "last_error": data.get("last_error"), "label": label,
            "enrolled": enrolled() is not None,
            "disk_attached": None if by_label is None else disk(label, by_label) is not None}


def age_days(time: str | None, now: _dt.datetime | None = None) -> float | None:
    try:
        t = _dt.datetime.fromisoformat(time or "")
    except ValueError:
        return None
    return ((now or snapshot._now()) - t).total_seconds() / 86400


def text(st: dict) -> str:
    lines = []
    h = st.get("home_snapshot")
    lines.append(f"Home snapshots: {h['count']}, newest {h['time']}" if h else
                 "Home snapshots: none yet (ai-home-snapshot.timer)")
    b = st.get("last_backup")
    if b:
        kinds = ", ".join(f"{k} {b[k]['id']}{' (incremental)' if b[k].get('incremental') else ''}"
                          for k in ("root", "home") if b.get(k, {}).get("id"))
        lines.append(f"Last backup: {b['time']} to {b['label']}"
                     f"{'' if b.get('encrypted') else ' (NOT encrypted)'}: {kinds}, "
                     f"{b.get('disk_free_gb', '?')} GB free")
    else:
        lines.append(f"Last backup: never. Format a disk with the label {st['label']} and "
                     "enroll it, see docs/agent.md#säkerhetskopior")
    if not st.get("enrolled", True):
        lines.append("No backup disk is enrolled: sudo ai-backup enroll")
    if st.get("last_error"):
        lines.append(f"Last error ({st['last_error']['time']}): {st['last_error']['error']}")
    if st["disk_attached"] is not None:
        lines.append(f"Backup disk: {'attached' if st['disk_attached'] else 'not attached'}")
    return "\n".join(lines)


# -- CLI --------------------------------------------------------------------------

def _locked(lock: Path):
    """Home snapshots and backups have a lock each: a first backup can take
    hours, and the hourly snapshots go on meanwhile."""
    _private_dir(lock.parent)
    f = open(lock, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-backup", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status", help="the last home snapshot and backup")
    sub.add_parser("enroll", help="make the attached disk labelled ai-backup the backup disk "
                   "(root)")
    sub.add_parser("list", help="home snapshots, and backups on the attached disk (root)")
    s = sub.add_parser("restore", help="copy a file or directory from a home snapshot (root)")
    s.add_argument("id")
    s.add_argument("path")
    sub.add_parser("snapshot-home", help="take a home snapshot now (root)")
    sub.add_parser("run", help="back up to the attached disk now (root)")
    args = p.parse_args(argv)
    try:
        if args.cmd in (None, "status"):
            st = status()
            print(json.dumps(st, indent=1) if args.json else text(st))
        elif args.cmd == "list":
            try:
                on_disk, why = disk_backups(), None
            except BackupError as exc:
                on_disk, why = None, str(exc)
            out = {"home": [{k: s[k] for k in ("id", "created", "created_by")}
                            for s in list_home()],
                   "disk": on_disk, "disk_error": why}
            if args.json:
                print(json.dumps(out, indent=1))
            else:
                for s in out["home"]:
                    print(f"home  {s['id']}  {s['created_by']}")
                for kind, items in (out["disk"] or {}).items():
                    for b in items:
                        print(f"disk  {kind:<4}  {b['id']}")
                if out["disk"] is None:
                    print(f"(no backups listed from the disk: {why or 'it is not attached'})")
        elif args.cmd == "enroll":
            info = enroll()
            print(json.dumps(info, indent=1) if args.json else
                  f"Enrolled the file system {info['uuid']} as the backup disk"
                  f"{'' if info['encrypted'] else ' (NOT encrypted)'}. Backups go only to it.")
        elif args.cmd == "restore":
            print(restore(args.id, args.path))
        elif args.cmd in ("snapshot-home", "run"):
            lock = _locked(LOCKS["home" if args.cmd == "snapshot-home" else "backup"])
            if lock is None:
                print(f"ai-backup {args.cmd} is already running", file=sys.stderr)
                return 0
            with lock:
                if args.cmd == "snapshot-home":
                    out = snapshot_home()
                else:
                    out = run()
                    if out is None:
                        print(f"no disk with the label {LABEL} is attached: nothing to do")
                        return 0
            print(json.dumps(out, indent=1))
    except (BackupError, SnapshotError) as exc:
        print(f"ai-backup: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
