"""Install AI-native LFS from the running system (the live USB) onto a disk.

    ai-install disks [--json]              disks it can install on
    ai-install plan  --disk D [--json]     what would be done, changes nothing
    ai-install run   --disk D --erase D --user NAME --fullname "Full Name"
                     --hostname H --password-stdin [--json]

The whole disk is erased and gets: an EFI partition (1 GiB), swap (the size
of the memory, for hibernation) and btrfs with the layout from the build
list: @, @home and @snapshots, and inside @ the subvolumes var/log,
var/cache (fresh) and var/lib/flatpak (copied). The system is copied with
btrfs send/receive from a read-only snapshot of the running root, so the
copy is exactly what runs and nothing changes while it is made. What only
belongs to the live USB (its user, autologin, the installer's polkit rule)
is listed in /usr/share/ai-live/manifest.json and removed from the copy,
and what must be unique per machine (machine-id, host keys, the agent's
secrets) is removed so that the first boot creates it (ai-firstboot).

Run as root. The graphical installer runs `run --json` and reads one JSON
object per line: {"step", "done", "total", "message"}, and at the end
{"done": true} or {"error": "..."}. The password is read from stdin, never
from the command line.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import snapshot

GIB = 1 << 30
MIN_SIZE = 64 * GIB
ESP_SIZE = 1 * GIB
MOUNT_OPTS = "noatime,compress=zstd"
FRESH = ("var/log", "var/cache")              # new, empty subvolumes in the copy
CARRY = ("var/lib/flatpak",)                  # copied with the system
MANIFEST = "usr/share/ai-live/manifest.json"
GROUPS = ("wheel", "ai-users", "audio", "video", "input", "render", "lpadmin", "netdev")
USERNAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
HOSTNAME = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$")
# Unique per machine: removed from the copy, made again at the first boot.
GENERALIZE = (
    "etc/ssh/ssh_host_*", "var/lib/systemd/random-seed", "var/lib/systemd/credential.secret",
    "etc/ai/credentials/*", "etc/ai/client/goose-secret", "var/lib/systemd/timers/*",
    "root/.bash_history", "var/lib/dbus/machine-id",
)
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C"}
LABEL = "AI-native LFS"


class InstallError(Exception):
    pass


def run(argv: list[str], what: str, input: str | None = None) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, input=input, env=ENV)
    except FileNotFoundError:
        raise InstallError(f"{what}: {argv[0]} is not installed") from None
    if p.returncode != 0:
        raise InstallError(f"{what}: {(p.stderr or p.stdout).strip()[-500:]}")
    return p.stdout


# --- disks -----------------------------------------------------------------------

def _lsblk() -> list[dict]:
    out = run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,TRAN,RM,RO,MODEL,FSTYPE,"
               "LABEL,PARTLABEL,MOUNTPOINTS"], "listing disks")
    return json.loads(out).get("blockdevices", [])


def _mounted(dev: dict) -> bool:
    if any(m for m in dev.get("mountpoints") or [] if m):
        return True
    return any(_mounted(c) for c in dev.get("children") or [])


def source_device(source: str = "/") -> tuple[str, str]:
    """The block device and subvolume of the running root: ('/dev/sdb2', '@')."""
    out = json.loads(run(["findmnt", "-J", "-v", "-o", "SOURCE,FSTYPE,FSROOT",
                          "--mountpoint", source], "finding the running root"))
    fs = out["filesystems"][0]
    if fs.get("fstype") != "btrfs":
        raise InstallError(f"{source} is {fs.get('fstype')}, not btrfs: run from the live USB")
    sub = (fs.get("fsroot") or "/").strip("/")
    if not sub:
        raise InstallError(f"{source} is the btrfs top level, not a subvolume like @")
    return fs["source"], sub


def _disk_of(dev: str, tree: list[dict]) -> str | None:
    for d in tree:
        if d.get("path") == dev:
            return d["path"]
        for c in d.get("children") or []:
            if c.get("path") == dev or _disk_of(dev, [c]):
                return d["path"]
    return None


def disks(min_size: int = MIN_SIZE, tree: list[dict] | None = None,
          source: str | None = None, allow_loop: bool = False) -> list[dict]:
    """Disks that can be installed on: not the one the running system is on,
    not read-only, big enough. Each says what is on it now."""
    tree = _lsblk() if tree is None else tree
    if source is None:
        try:
            source = source_device()[0]
        except (InstallError, KeyError, IndexError, ValueError):
            source = ""
    src_disk = _disk_of(source, tree) if source else None
    out = []
    for d in tree:
        kind = d.get("type")
        if kind != "disk" and not (allow_loop and kind == "loop"):
            continue
        if d.get("name", "").startswith(("zram", "sr")):
            continue
        why = None
        if d["path"] == src_disk:
            why = "the running system is on it"
        elif d.get("ro") in (True, "1", 1):
            why = "read-only"
        elif int(d.get("size") or 0) < min_size:
            why = f"smaller than {min_size // GIB} GiB"
        elif _mounted(d):
            why = "something on it is mounted"
        out.append({
            "path": d["path"], "size": int(d.get("size") or 0),
            "model": (d.get("model") or "").strip(), "transport": d.get("tran") or "",
            "removable": d.get("rm") in (True, "1", 1),
            "partitions": [{"path": c["path"], "size": int(c.get("size") or 0),
                            "fstype": c.get("fstype") or "", "label": c.get("label") or
                            c.get("partlabel") or ""} for c in d.get("children") or []],
            "usable": why is None, "why_not": why})
    return out


def part(disk: str, n: int) -> str:
    """/dev/nvme0n1 → /dev/nvme0n1p1, /dev/sda → /dev/sda1."""
    return f"{disk}p{n}" if disk[-1].isdigit() else f"{disk}{n}"


def memory_size(meminfo: Path = Path("/proc/meminfo")) -> int:
    for line in meminfo.read_text().splitlines():
        if line.startswith("MemTotal:"):
            kib = int(line.split()[1])
            return -(-kib * 1024 // GIB) * GIB          # whole GiB, rounded up
    raise InstallError("cannot read the memory size")


# --- the plan --------------------------------------------------------------------

@dataclass
class Options:
    disk: str
    user: str = ""
    fullname: str = ""
    hostname: str = "ai-lfs"
    timezone: str = "Europe/Stockholm"
    password: str = field(default="", repr=False)
    swap: int = 0                     # bytes; 0 = the memory size
    source: str = "/"
    min_size: int = MIN_SIZE
    nvram: bool = True                # add a UEFI boot entry with efibootmgr
    bootloader: bool = True
    allow_loop: bool = False


STEPS = ("check", "partition", "format", "copy", "subvolumes", "clean", "configure",
         "user", "bootloader", "finish")


def plan(o: Options) -> dict:
    swap = o.swap or memory_size()
    return {"disk": o.disk, "erases": True,
            "partitions": [
                {"path": part(o.disk, 1), "size": ESP_SIZE, "use": "EFI (vfat)"},
                {"path": part(o.disk, 2), "size": swap, "use": "swap (hibernation)"},
                {"path": part(o.disk, 3), "size": None, "use": "btrfs: @, @home, @snapshots"}],
            "copies_from": o.source, "user": o.user, "hostname": o.hostname,
            "timezone": o.timezone, "steps": list(STEPS)}


def check(o: Options, tree: list[dict] | None = None, source: str | None = None) -> None:
    if os.geteuid() != 0:
        raise InstallError("ai-install must run as root")
    if not USERNAME.match(o.user or "") or o.user in ("root", "live", "ai", "ai-llm"):
        raise InstallError(f"not a usable user name: {o.user!r} (small letters, digits, - and _)")
    if any(c in o.fullname for c in ":\n,"):
        raise InstallError("the full name may not contain ':', ',' or a line break")
    if not HOSTNAME.match(o.hostname):
        raise InstallError(f"not a usable host name: {o.hostname!r}")
    if len(o.password) < 1 or "\n" in o.password:
        raise InstallError("a password is needed")
    usable = {d["path"]: d for d in disks(o.min_size, tree, source, o.allow_loop)}
    d = usable.get(o.disk)
    if d is None:
        raise InstallError(f"{o.disk} is not a disk")
    if not d["usable"]:
        raise InstallError(f"cannot install on {o.disk}: {d['why_not']}")


# --- running ---------------------------------------------------------------------

class Progress:
    def __init__(self, as_json: bool, out=None):
        self.as_json, self.out, self.n = as_json, out or sys.stdout, 0

    def step(self, name: str, message: str) -> None:
        self.n += 1
        if self.as_json:
            line = json.dumps({"step": name, "done": self.n - 1, "total": len(STEPS),
                               "message": message})
        else:
            line = f"[{self.n}/{len(STEPS)}] {message}"
        print(line, file=self.out, flush=True)

    def end(self, error: str | None = None) -> None:
        if self.as_json:
            print(json.dumps({"error": error} if error else {"done": True}),
                  file=self.out, flush=True)
        elif error:
            print(f"ai-install: {error}", file=sys.stderr)
        else:
            print("Done. Remove the USB stick and restart.", file=self.out, flush=True)


def _settle(disk: str, n: int, wait: float = 10.0) -> None:
    """Wait for the kernel and udev to show the new partitions. sfdisk asks
    the kernel to reread the table; partx covers the case where it could not."""
    for flag in ("-a", "-u"):
        subprocess.run(["partx", flag, disk], capture_output=True, env=ENV)
    if shutil.which("udevadm", path=ENV["PATH"]):
        subprocess.run(["udevadm", "settle", "-t", "10"], env=ENV, capture_output=True)
    deadline = time.monotonic() + wait
    while not all(Path(part(disk, i)).exists() for i in range(1, n + 1)):
        if time.monotonic() > deadline:
            raise InstallError(f"the partitions on {disk} did not appear after partitioning")
        time.sleep(0.2)


def _uuid(dev: str, kind: str = "UUID") -> str:
    return run(["blkid", "-s", kind, "-o", "value", dev], f"reading the {kind} of {dev}").strip()


def _send(src: Path, dst_dir: Path) -> None:
    """btrfs send src | btrfs receive dst_dir."""
    send = subprocess.Popen(["btrfs", "send", "-q", str(src)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=ENV)
    recv = subprocess.run(["btrfs", "receive", "-q", str(dst_dir)], stdin=send.stdout,
                          capture_output=True, env=ENV)
    send.stdout.close()
    err = send.stderr.read().decode(errors="replace")
    if send.wait() != 0 or recv.returncode != 0:
        raise InstallError(f"copying {src.name}: {err.strip() or recv.stderr.decode().strip()}")


def _copy_subvolume(src_top: Path, src: str, dst_top: Path, dst: str, tag: str) -> None:
    """A writable copy of src_top/src at dst_top/dst, through a read-only
    snapshot (send needs one); the received read-only copy is replaced by a
    writable snapshot of it, so the new system has no received_uuid."""
    ro = f".ai-install-{tag}"
    run(["btrfs", "subvolume", "snapshot", "-r", str(src_top / src), str(src_top / ro)],
        f"snapshot of {src}")
    try:
        _send(src_top / ro, dst_top)
        target = dst_top / dst
        if target.exists():
            target.rmdir()                              # the empty placeholder
        run(["btrfs", "subvolume", "snapshot", str(dst_top / ro), str(target)],
            f"making {dst} writable")
        run(["btrfs", "subvolume", "delete", str(dst_top / ro)], "cleaning up")
    finally:
        subprocess.run(["btrfs", "subvolume", "delete", str(src_top / ro)],
                       capture_output=True, env=ENV)


def _inside(root: Path, rel: str) -> Path:
    p = Path(os.path.normpath(root / rel.lstrip("/")))
    if p == root or root not in p.parents:
        raise InstallError(f"refusing a path outside the new system: {rel}")
    return p


def _remove(p: Path) -> None:
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p)


def live_cleanup(root: Path) -> list[str]:
    """Remove what the manifest says belongs only to the live USB."""
    mf = root / MANIFEST
    if not mf.is_file():
        return []
    data = json.loads(mf.read_text())
    done = []
    for rel in data.get("remove", []):
        p = _inside(root, rel)
        if p.exists() or p.is_symlink():
            _remove(p)
            done.append(rel)
    for user in data.get("users", []):
        if user in _names(root / "etc/passwd"):
            run(["userdel", "-R", str(root), user], f"removing the live user {user}")
            done.append(f"user {user}")
    _remove(mf)
    return done


def generalize(root: Path) -> None:
    for pattern in GENERALIZE:
        for p in root.glob(pattern):
            _remove(p)
    (root / "etc/machine-id").write_text("uninitialized\n")
    os.chmod(root / "etc/machine-id", 0o444)


def _names(path: Path) -> set[str]:
    try:
        return {line.split(":", 1)[0] for line in path.read_text().splitlines() if ":" in line}
    except OSError:
        return set()


def fstab(root_uuid: str, esp_uuid: str, swap_uuid: str) -> str:
    r = f"UUID={root_uuid}"
    return (f"# Written by ai-install. See docs/bygglista.md, fas 2.\n"
            f"{r}  /            btrfs  subvol=@,{MOUNT_OPTS}           0 0\n"
            f"{r}  /home        btrfs  subvol=@home,{MOUNT_OPTS}       0 0\n"
            f"{r}  /.snapshots  btrfs  subvol=@snapshots,{MOUNT_OPTS}  0 0\n"
            f"UUID={esp_uuid}  /boot/efi  vfat  umask=0077  0 2\n"
            f"UUID={swap_uuid}  none  swap  defaults  0 0\n")


def grub_cfg(root_uuid: str, root_partuuid: str, swap_partuuid: str) -> str:
    return f"""# Written by ai-install. The kernel needs PARTUUID (no initramfs);
# GRUB finds the files by the filesystem's UUID. See docs/kernel.md.
set default=0
set timeout=3

insmod part_gpt
insmod btrfs
search --no-floppy --fs-uuid --set=root {root_uuid}

menuentry "{LABEL}" {{
    linux /@/boot/vmlinuz-ai root=PARTUUID={root_partuuid} rootwait rootflags=subvol=@ ro resume=PARTUUID={swap_partuuid}
}}
"""


def configure(root: Path, o: Options, uuids: dict) -> None:
    (root / "etc/fstab").write_text(fstab(uuids["root"], uuids["esp"], uuids["swap"]))
    (root / "etc/hostname").write_text(o.hostname + "\n")
    zone = root / "usr/share/zoneinfo" / o.timezone
    if ".." in Path(o.timezone).parts or not zone.is_file():
        raise InstallError(f"unknown time zone {o.timezone!r}")
    lt = root / "etc/localtime"
    if lt.exists() or lt.is_symlink():
        lt.unlink()
    lt.symlink_to(Path("../usr/share/zoneinfo") / o.timezone)


def add_user(root: Path, o: Options) -> None:
    existing = _names(root / "etc/group")
    groups = [g for g in GROUPS if g in existing]
    argv = ["useradd", "-R", str(root), "-m", "-U", "-s", "/bin/bash", "-c", o.fullname or o.user]
    if groups:
        argv += ["-G", ",".join(groups)]
    run(argv + [o.user], f"creating the user {o.user}")
    # Hashed here and handed over as a hash (-e): chpasswd would otherwise
    # start PAM inside the new system. Through stdin, never on a command line.
    hashed = run(["openssl", "passwd", "-6", "-stdin"], "hashing the password",
                 input=o.password + "\n").strip()
    if not hashed.startswith("$6$"):
        raise InstallError("hashing the password gave something unexpected")
    run(["chpasswd", "-e", "-R", str(root)], "setting the password",
        input=f"{o.user}:{hashed}\n")
    run(["passwd", "-R", str(root), "-l", "root"], "locking root's password")
    sudoers = root / "etc/sudoers.d"
    if sudoers.is_dir() and not _wheel_rule(root):
        rule = sudoers / "10-ai-install-wheel"
        rule.write_text("# Written by ai-install: the user made at installation may use sudo.\n"
                        "%wheel ALL=(ALL:ALL) ALL\n")
        os.chmod(rule, 0o440)


def _wheel_rule(root: Path) -> bool:
    files = [root / "etc/sudoers"] + sorted((root / "etc/sudoers.d").glob("*"))
    for f in files:
        try:
            if re.search(r"^\s*%wheel\s", f.read_text(), re.M):
                return True
        except OSError:
            pass
    return False


def bootloader(root: Path, o: Options, uuids: dict) -> None:
    run(["grub-install", "--target=x86_64-efi", f"--efi-directory={root / 'boot/efi'}",
         f"--boot-directory={root / 'boot'}", "--removable", "--no-nvram"], "installing GRUB")
    (root / "boot/grub").mkdir(parents=True, exist_ok=True)
    (root / "boot/grub/grub.cfg").write_text(
        grub_cfg(uuids["root"], uuids["root_partuuid"], uuids["swap_partuuid"]))
    if o.nvram and Path("/sys/firmware/efi").is_dir():
        run(["efibootmgr", "-q", "-c", "-d", o.disk, "-p", "1", "-L", LABEL,
             "-l", r"\EFI\BOOT\BOOTX64.EFI"], "adding the UEFI boot entry")


def install(o: Options, progress: Progress, tree: list[dict] | None = None,
            settle=_settle, now: _dt.datetime | None = None) -> None:
    progress.step("check", f"Checking {o.disk}")
    src_dev, src_sub = source_device(o.source)
    check(o, tree, src_dev)
    swap = o.swap or memory_size()
    tag = (now or _dt.datetime.now()).strftime("%Y%m%d-%H%M%S")

    progress.step("partition", f"Erasing {o.disk} and making partitions")
    run(["wipefs", "-a", o.disk], f"erasing {o.disk}")
    run(["sfdisk", "-q", "--wipe", "always", o.disk], "partitioning",
        input=(f"label: gpt\n"
               f"size={ESP_SIZE // 512}, type=uefi, name=EFI\n"
               f"size={swap // 512}, type=swap, name=lfs-swap\n"
               f"type=linux, name=lfs\n"))
    settle(o.disk, 3)
    esp, swp, rootp = part(o.disk, 1), part(o.disk, 2), part(o.disk, 3)

    progress.step("format", "Making the file systems")
    run(["mkfs.vfat", "-F", "32", "-n", "EFI", esp], "formatting the EFI partition")
    run(["mkswap", "-L", "lfs-swap", swp], "making swap")
    run(["mkfs.btrfs", "-q", "-f", "-L", "lfs", rootp], "formatting btrfs")

    work = Path(tempfile.mkdtemp(prefix="ai-install-", dir="/run" if Path("/run").is_dir()
                                 else None))                           # 0700
    src_top, dst_top, root = work / "src", work / "dst", work / "root"
    mounts: list[Path] = []

    def mount(dev: str, at: Path, opts: str) -> None:
        at.mkdir(parents=True, exist_ok=True)
        run(["mount", "-o", opts, dev, str(at)], f"mounting {dev}")
        mounts.append(at)

    try:
        mount(src_dev, src_top, "subvolid=5")       # rw: the snapshot is made here
        mount(rootp, dst_top, f"subvolid=5,{MOUNT_OPTS}")

        progress.step("copy", "Copying the system (this takes a while)")
        _copy_subvolume(src_top, src_sub, dst_top, "@", tag)
        for sv in ("@home", "@snapshots"):
            run(["btrfs", "subvolume", "create", str(dst_top / sv)], f"creating {sv}")

        progress.step("subvolumes", "Creating /var/log, /var/cache and copying Flatpak programs")
        nested = {p[len(src_sub) + 1:] for p in snapshot._nested(src_top, src_sub)}
        for rel in sorted(nested | set(FRESH)):
            target = _inside(dst_top / "@", rel)
            if rel in CARRY and rel in nested:
                target.parent.mkdir(parents=True, exist_ok=True)
                _copy_subvolume(src_top, f"{src_sub}/{rel}", dst_top, f"@/{rel}",
                                f"{tag}-{rel.replace('/', '-')}")
            else:
                if target.is_symlink() or target.is_file():
                    target.unlink()
                elif target.exists():
                    shutil.rmtree(target)       # the live USB's logs and cache stay behind
                target.parent.mkdir(parents=True, exist_ok=True)
                run(["btrfs", "subvolume", "create", str(target)], f"creating {rel}")
        for rel in CARRY:
            if rel not in nested:
                target = _inside(dst_top / "@", rel)
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    run(["btrfs", "subvolume", "create", str(target)], f"creating {rel}")

        mount(rootp, root, f"subvol=@,{MOUNT_OPTS}")
        mount(rootp, root / "home", f"subvol=@home,{MOUNT_OPTS}")
        mount(rootp, root / ".snapshots", f"subvol=@snapshots,{MOUNT_OPTS}")
        mount(esp, root / "boot/efi", "umask=0077")

        progress.step("clean", "Removing what only belongs to the live USB")
        live_cleanup(root)
        generalize(root)

        uuids = {"root": _uuid(rootp), "esp": _uuid(esp), "swap": _uuid(swp),
                 "root_partuuid": _uuid(rootp, "PARTUUID"), "swap_partuuid": _uuid(swp, "PARTUUID")}
        progress.step("configure", "Writing fstab, host name and time zone")
        configure(root, o, uuids)

        progress.step("user", f"Creating the user {o.user}")
        add_user(root, o)

        progress.step("bootloader", "Installing GRUB")
        if o.bootloader:
            bootloader(root, o, uuids)

        progress.step("finish", "Writing everything to the disk")
        subprocess.run(["sync"], env=ENV)
    finally:
        for m in reversed(mounts):
            subprocess.run(["umount", str(m)], capture_output=True, env=ENV)
        shutil.rmtree(work, ignore_errors=True)


# --- CLI -------------------------------------------------------------------------

def _size(n: int) -> str:
    return f"{n / GIB:.0f} GiB" if n else "the rest"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-install", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true", help="JSON output (for the graphical installer)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("disks", help="disks it can install on")
    pl = sub.add_parser("plan", help="what would be done; changes nothing")
    r = sub.add_parser("run", help="erase the disk and install")
    for a in (pl, r):
        a.add_argument("--disk", required=True)
        a.add_argument("--swap-gib", type=int, default=0)
        a.add_argument("--user", default="")
        a.add_argument("--hostname", default="ai-lfs")
        a.add_argument("--timezone", default="Europe/Stockholm")
    r.add_argument("--erase", required=True, help="the disk again, to confirm it is erased")
    r.add_argument("--fullname", default="")
    r.add_argument("--password-stdin", action="store_true", required=True)
    r.add_argument("--no-nvram", action="store_true", help="do not add a UEFI boot entry")
    args = p.parse_args(argv)
    out = sys.stdout
    try:
        if args.cmd == "disks":
            ds = disks()
            if args.json:
                print(json.dumps(ds, indent=1), file=out)
            for d in ([] if args.json else ds):
                state = "" if d["usable"] else f"  (not usable: {d['why_not']})"
                print(f"{d['path']}  {d['size'] / GIB:.0f} GiB  {d['model']} {d['transport']}{state}",
                      file=out)
            return 0
        o = Options(disk=args.disk, user=args.user, hostname=args.hostname,
                    timezone=args.timezone, swap=args.swap_gib * GIB)
        if args.cmd == "plan":
            pl_ = plan(o)
            if args.json:
                print(json.dumps(pl_, indent=1), file=out)
            else:
                print(f"{o.disk} is ERASED and gets:", file=out)
                for q in pl_["partitions"]:
                    print(f"  {q['path']}  {_size(q['size'] or 0)}  {q['use']}", file=out)
            return 0
        if args.erase != args.disk:
            raise InstallError("--erase must name the same disk as --disk")
        o.fullname = args.fullname
        o.nvram = not args.no_nvram
        o.password = sys.stdin.readline().rstrip("\n")
    except (InstallError, OSError, ValueError) as e:
        print(json.dumps({"error": str(e)}) if args.json else f"ai-install: {e}",
              file=out if args.json else sys.stderr)
        return 1
    progress = Progress(args.json, out)
    try:
        install(o, progress)
    except (InstallError, snapshot.SnapshotError, OSError) as e:
        progress.end(str(e))
        return 1
    progress.end()
    return 0


if __name__ == "__main__":
    sys.exit(main())
