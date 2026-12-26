"""ai-install: the pure parts, and a whole installation from a fake live
system onto a loop disk, with real sfdisk, mkfs, btrfs send/receive,
useradd and grub-install. That part needs root, loop devices and the tools,
and is skipped otherwise."""

import io
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from ai_agent import installer
from ai_agent.installer import GIB, InstallError, Options


def test_partition_names():
    assert installer.part("/dev/nvme0n1", 3) == "/dev/nvme0n1p3"
    assert installer.part("/dev/loop0", 1) == "/dev/loop0p1"
    assert installer.part("/dev/sda", 2) == "/dev/sda2"


def test_memory_size_rounds_up_to_whole_gib(tmp_path):
    mi = tmp_path / "meminfo"
    mi.write_text("MemTotal:       15728640 kB\nMemFree: 1 kB\n")      # 15 GiB
    assert installer.memory_size(mi) == 15 * GIB
    mi.write_text("MemTotal:       15400000 kB\n")
    assert installer.memory_size(mi) == 15 * GIB
    mi.write_text("MemTotal:       16100000 kB\n")
    assert installer.memory_size(mi) == 16 * GIB


TREE = [
    {"name": "nvme0n1", "path": "/dev/nvme0n1", "size": 512 * GIB, "type": "disk",
     "tran": "nvme", "rm": False, "ro": False, "model": "WD SN7100S", "mountpoints": [None],
     "children": [{"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "size": GIB, "type": "part",
                   "fstype": "vfat", "label": "EFI", "mountpoints": [None]}]},
    {"name": "sda", "path": "/dev/sda", "size": 32 * GIB, "type": "disk", "tran": "usb",
     "rm": True, "ro": False, "model": "USB stick", "mountpoints": [None],
     "children": [{"name": "sda2", "path": "/dev/sda2", "size": 30 * GIB, "type": "part",
                   "fstype": "btrfs", "mountpoints": ["/"]}]},
    {"name": "sdb", "path": "/dev/sdb", "size": 128 * GIB, "type": "disk", "tran": "usb",
     "rm": True, "ro": False, "model": "Other", "mountpoints": [None],
     "children": [{"name": "sdb1", "path": "/dev/sdb1", "size": 128 * GIB, "type": "part",
                   "fstype": "exfat", "mountpoints": ["/media/x"]}]},
    {"name": "sdc", "path": "/dev/sdc", "size": 16 * GIB, "type": "disk", "ro": False,
     "mountpoints": [None]},
    {"name": "zram0", "path": "/dev/zram0", "size": 128 * GIB, "type": "disk",
     "mountpoints": ["[SWAP]"]},
    {"name": "loop0", "path": "/dev/loop0", "size": 128 * GIB, "type": "loop",
     "mountpoints": [None]},
]


def test_disks_says_which_can_be_used_and_why_not():
    ds = {d["path"]: d for d in installer.disks(tree=TREE, source="/dev/sda2")}
    assert set(ds) == {"/dev/nvme0n1", "/dev/sda", "/dev/sdb", "/dev/sdc"}
    assert ds["/dev/nvme0n1"]["usable"] and ds["/dev/nvme0n1"]["model"] == "WD SN7100S"
    assert ds["/dev/nvme0n1"]["partitions"][0]["label"] == "EFI"
    assert ds["/dev/sda"]["why_not"] == "the running system is on it"
    assert ds["/dev/sdb"]["why_not"] == "something on it is mounted"
    assert "smaller than" in ds["/dev/sdc"]["why_not"]


def _opts(**kw):
    base = dict(disk="/dev/nvme0n1", user="felix", fullname="Felix", hostname="legion",
                password="hemligt")
    base.update(kw)
    return Options(**base)


@pytest.mark.skipif(os.geteuid() != 0, reason="the checks start with 'are we root'")
@pytest.mark.parametrize("change, error", [
    ({"user": "root"}, "user name"), ({"user": "Felix"}, "user name"),
    ({"user": "live"}, "user name"), ({"fullname": "a:b"}, "full name"),
    ({"hostname": "a b"}, "host name"), ({"password": ""}, "password"),
    ({"disk": "/dev/sda"}, "running system"), ({"disk": "/dev/sdx"}, "not a disk"),
])
def test_check_refuses(change, error):
    with pytest.raises(InstallError, match=error):
        installer.check(_opts(**change), TREE, "/dev/sda2")


@pytest.mark.skipif(os.geteuid() != 0, reason="the checks start with 'are we root'")
def test_check_accepts_a_good_request():
    installer.check(_opts(), TREE, "/dev/sda2")


def test_fstab_and_grub_use_the_right_identifiers():
    f = installer.fstab("R", "E", "S")
    assert "UUID=R  /            btrfs  subvol=@," in f
    assert "UUID=R  /home        btrfs  subvol=@home," in f
    assert "UUID=R  /.snapshots  btrfs  subvol=@snapshots," in f
    assert "UUID=E  /boot/efi  vfat  umask=0077" in f
    assert "UUID=S  none  swap  defaults  0 0" in f
    g = installer.grub_cfg("R", "RP", "SP")
    assert "search --no-floppy --fs-uuid --set=root R" in g
    # No initramfs: the kernel only understands PARTUUID (docs/kernel.md).
    assert "root=PARTUUID=RP rootwait rootflags=subvol=@ ro resume=PARTUUID=SP" in g
    assert "root=UUID" not in g
    # The rescue entry: the last kernel that worked, same root and resume=
    # (without it a hibernated system would be resumed over a changed disk),
    # and only when there is such a kernel.
    first, rescue = g.split("if [ -f /@/boot/vmlinuz-good ]; then")
    assert "vmlinuz-ai" in first and "vmlinuz-good" not in first
    assert ("linux /@/boot/vmlinuz-good root=PARTUUID=RP rootwait rootflags=subvol=@ ro "
            "resume=PARTUUID=SP systemd.unit=multi-user.target") in rescue
    assert g.isascii()
    if shutil.which("grub-script-check"):
        assert subprocess.run(["grub-script-check"], input=g, text=True).returncode == 0


def test_live_cleanup_stays_inside_the_new_system(tmp_path):
    root = tmp_path / "root"
    (root / "usr/share/ai-live").mkdir(parents=True)
    (root / "etc").mkdir()
    (root / "etc/passwd").write_text("root:x:0:0::/root:/bin/bash\n")
    outside = tmp_path / "keep"
    outside.write_text("x")
    (root / installer.MANIFEST).write_text(json.dumps({"remove": ["../keep"]}))
    with pytest.raises(InstallError, match="outside"):
        installer.live_cleanup(root)
    assert outside.exists()


def test_run_needs_the_disk_named_twice(capsys):
    assert installer.main(["--json", "run", "--disk", "/dev/nvme0n1", "--erase", "/dev/sda",
                           "--user", "felix", "--password-stdin"]) == 1
    assert "same disk" in json.loads(capsys.readouterr().out)["error"]


# --- a whole installation on loop disks ---------------------------------------------

def _sh(*argv, input=None):
    return subprocess.run(argv, check=True, capture_output=True, text=True, input=input).stdout


def _loop(img: Path, size: int) -> str:
    with open(img, "wb") as f:
        f.truncate(size)
    return _sh("losetup", "-f", "--show", "-P", str(img)).strip()


def _nodes(disk: str) -> None:
    """No udev here: make the partition nodes from sysfs."""
    name = Path(disk).name
    for d in Path("/sys/block", name).glob(f"{name}p*"):
        node = Path("/dev", d.name)
        if not node.exists():
            major, minor = (d / "dev").read_text().strip().split(":")
            os.mknod(node, 0o600 | 0o060000, os.makedev(int(major), int(minor)))


def _settle(disk: str, n: int) -> None:
    subprocess.run(["partx", "-a", disk], capture_output=True)
    subprocess.run(["partx", "-u", disk], capture_output=True)
    _nodes(disk)
    for i in range(1, n + 1):
        assert Path(installer.part(disk, i)).exists()


PASSWD = """root:x:0:0:root:/root:/bin/bash
live:x:1000:1000:Live:/home/live:/bin/bash
ai:x:980:980::/var/lib/ai:/usr/sbin/nologin
"""
GROUP = """root:x:0:
wheel:x:97:live
audio:x:11:live
video:x:12:live
ai-users:x:979:live
ai:x:980:
live:x:1000:
"""
SHADOW = """root:*:20000:0:99999:7:::
live::20000:0:99999:7:::
ai:!:20000:0:99999:7:::
"""


def _fake_live_system(top: Path) -> None:
    """The live USB's @, with what the installer has to carry, leave or remove."""
    _sh("btrfs", "subvolume", "create", str(top / "@"))
    _sh("btrfs", "subvolume", "create", str(top / "@home"))
    r = top / "@"
    for d in ("etc/ssh", "etc/sudoers.d", "etc/default", "etc/polkit-1/rules.d",
              "etc/ai/credentials", "etc/ai/client", "var/lib/systemd", "var/lib",
              "usr/share/ai-live", "usr/share/zoneinfo/Europe", "boot", "root", "home",
              "etc/NetworkManager/system-connections", "etc/greetd"):
        (r / d).mkdir(parents=True, exist_ok=True)
    (r / "etc/passwd").write_text(PASSWD)
    (r / "etc/group").write_text(GROUP)
    (r / "etc/shadow").write_text(SHADOW)
    (r / "etc/gshadow").write_text("".join(f"{line.split(':')[0]}:!::\n"
                                           for line in GROUP.splitlines()))
    for f in ("shadow", "gshadow"):
        os.chmod(r / "etc" / f, 0o600)
    (r / "etc/login.defs").write_text("UID_MIN 1000\nGID_MIN 1000\nENCRYPT_METHOD SHA512\n"
                                      "USERGROUPS_ENAB yes\nCREATE_HOME yes\n")
    (r / "etc/default/useradd").write_text("SHELL=/bin/bash\n")
    (r / "etc/sudoers").write_text("root ALL=(ALL:ALL) ALL\n@includedir /etc/sudoers.d\n")
    (r / "etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")
    (r / "etc/ssh/ssh_host_ed25519_key").write_text("PRIVATE\n")
    (r / "etc/ai/credentials/anthropic").write_text("SECRET\n")
    (r / "etc/ai/client/goose-secret").write_text("SECRET\n")
    (r / "var/lib/systemd/random-seed").write_text("seed")
    (r / "etc/NetworkManager/system-connections/hem.nmconnection").write_text("[wifi]\n")
    (r / "etc/greetd/live-autologin.toml").write_text("user = \"live\"\n")
    (r / "etc/polkit-1/rules.d/49-ai-live.rules").write_text("// live\n")
    (r / "boot/vmlinuz-ai").write_text("kernel")
    shutil.copy("/usr/share/zoneinfo/Europe/Stockholm", r / "usr/share/zoneinfo/Europe/")
    (r / installer.MANIFEST).write_text(json.dumps({
        "remove": ["etc/greetd/live-autologin.toml", "etc/polkit-1/rules.d/49-ai-live.rules",
                   "usr/share/applications/lfs.ainative.Installer.desktop"],
        "users": ["live"]}))
    # Nested subvolumes: Flatpak programs and the Nix store are carried, logs
    # are not.
    _sh("btrfs", "subvolume", "create", str(r / "var/lib/flatpak"))
    (r / "var/lib/flatpak/app.txt").write_text("an app")
    _sh("btrfs", "subvolume", "create", str(r / "nix"))
    (r / "nix/store").mkdir()
    (r / "nix/store/abc-hello").write_text("hello")
    _sh("btrfs", "subvolume", "create", str(r / "var/log"))
    (r / "var/log/live.log").write_text("live boot")
    (r / "var/cache").mkdir()
    (r / "var/cache/big").write_text("cache")
    (top / "@home/live").mkdir()
    (top / "@home/live/notes.txt").write_text("not copied")


@pytest.fixture
def machine(tmp_path):
    need = ("mkfs.btrfs", "sfdisk", "mkfs.vfat", "mkswap", "useradd", "chpasswd",
            "grub-install", "partx", "losetup")
    if os.geteuid() != 0 or not all(shutil.which(t) for t in need):
        pytest.skip("needs root, btrfs-progs, sfdisk, dosfstools, shadow and grub")
    if not Path("/usr/lib/grub/x86_64-efi").is_dir():
        pytest.skip("needs GRUB's x86_64-efi modules")
    loops = []
    try:
        loops.append(_loop(tmp_path / "live.img", 512 << 20))
        loops.append(_loop(tmp_path / "disk.img", 3 * GIB))
        loops.append(_loop(tmp_path / "stick.img", 3 * GIB))
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("no loop devices")
    live, disk, stick = loops
    top, root = tmp_path / "livetop", tmp_path / "liveroot"
    top.mkdir()
    root.mkdir()
    try:
        _sh("mkfs.btrfs", "-q", "-f", live)
        _sh("mount", live, str(top))
        _fake_live_system(top)
        _sh("mount", "-o", "subvol=@", live, str(root))
        yield {"live": live, "disk": disk, "stick": stick, "source": str(root), "top": top,
               "tmp": tmp_path}
    finally:
        subprocess.run(["umount", "-R", str(root)], capture_output=True)
        subprocess.run(["umount", str(top)], capture_output=True)
        for lo in loops:
            subprocess.run(["losetup", "-d", lo], capture_output=True)
            for n in Path("/dev").glob(f"{Path(lo).name}p*"):
                n.unlink()


def _mount(dev, at, opts=None):
    at.mkdir(parents=True, exist_ok=True)
    _sh("mount", *(["-o", opts] if opts else []), dev, str(at))


def _esp_without_vfat(machine, monkeypatch):
    """Stand-ins for what this container cannot do. Its kernel has no vfat, so
    a plain directory is mounted as the ESP, and grub-install (which refuses
    an ESP that is not FAT) is only checked for what it is asked to do; the
    fake systems have no GRUB of their own for the chroot either. Returns
    where the ESP's files end up, or None when vfat works."""
    vfat = "vfat" in Path("/proc/filesystems").read_text()
    fake = None if vfat else machine["tmp"] / "fake-esp"
    real_run = installer.run

    def fake_grub(efi: Path) -> str:
        (efi / "EFI/BOOT").mkdir(parents=True, exist_ok=True)
        (efi / "EFI/BOOT/BOOTX64.EFI").write_text("grub")
        return ""

    def run(argv, what, input=None):
        if fake and argv[:3] == ["mount", "-o", "umask=0077"]:
            shutil.rmtree(fake, ignore_errors=True)       # a new, empty ESP
            fake.mkdir()
            argv = ["mount", "--bind", str(fake), argv[-1]]
        elif argv[0] == "chroot" and argv[2] == "grub-install":
            assert "--efi-directory=/boot/efi" in argv and "--removable" in argv
            assert Path(argv[1], "dev/null").exists(), "/dev is not bound into the chroot"
            return fake_grub(Path(argv[1], "boot/efi"))
        elif fake and argv[0] == "grub-install":
            assert "--removable" in argv and "--no-nvram" in argv
            efi = next(a.split("=", 1)[1] for a in argv if a.startswith("--efi-directory="))
            assert efi.endswith("/boot/efi")
            return fake_grub(Path(efi))
        return real_run(argv, what, input)
    monkeypatch.setattr(installer, "run", run)
    return fake


def test_install_onto_a_loop_disk(machine, monkeypatch):
    disk, tmp = machine["disk"], machine["tmp"]
    fake_esp = _esp_without_vfat(machine, monkeypatch)
    o = Options(disk=disk, user="felix", fullname="Felix Arvid", hostname="legion",
                password="rätt häst batteri", swap=256 << 20, source=machine["source"],
                min_size=GIB, nvram=False, allow_loop=True)
    out = io.StringIO()
    installer.install(o, installer.Progress(True, out), settle=_settle)
    steps = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [s["step"] for s in steps] == list(installer.STEPS)
    assert not any(Path("/run").glob("ai-install-*")), "the work directory is left behind"
    assert disk not in _sh("findmnt", "-rn", "-o", "SOURCE"), "something is still mounted"

    # The partitions.
    table = json.loads(_sh("sfdisk", "-J", disk))["partitiontable"]
    names = [p.get("name") for p in table["partitions"]]
    assert table["label"] == "gpt" and names == ["EFI", "lfs-swap", "lfs"]
    esp, swp, rootp = (installer.part(disk, i) for i in (1, 2, 3))
    assert _sh("blkid", "-s", "TYPE", "-o", "value", esp).strip() == "vfat"
    assert _sh("blkid", "-s", "TYPE", "-o", "value", swp).strip() == "swap"

    # The subvolumes, mounted the way the fstab says.
    top = tmp / "newtop"
    _mount(rootp, top)
    try:
        listing = _sh("btrfs", "subvolume", "list", str(top))
        for sv in ("path @\n", "path @home\n", "path @snapshots\n", "path @/var/lib/flatpak\n",
                   "path @/nix\n", "path @/var/log\n", "path @/var/cache\n"):
            assert sv in listing + "\n", sv
        assert ".ai-install" not in listing
        # Writable, and not a received copy (snapper and send -p rely on that).
        assert _sh("btrfs", "property", "get", str(top / "@"), "ro").strip() == "ro=false"
        show = _sh("btrfs", "subvolume", "show", str(top / "@"))
        received = next(x for x in show.splitlines() if "Received UUID" in x)
        assert received.split()[-1] == "-", received
        r = top / "@"
        assert (r / "boot/vmlinuz-ai").read_text() == "kernel"
        assert (r / "var/lib/flatpak/app.txt").read_text() == "an app"
        assert (r / "nix/store/abc-hello").read_text() == "hello"
        assert not (r / "var/log/live.log").exists() and not (r / "var/cache/big").exists()
        assert not list((top / "@home").glob("live")), "the live user's home came along"
        assert (top / "@home/felix").is_dir()

        # Live-only things and per-machine secrets are gone; the wifi stays.
        assert not (r / "etc/greetd/live-autologin.toml").exists()
        assert not (r / "etc/polkit-1/rules.d/49-ai-live.rules").exists()
        assert not (r / installer.MANIFEST).exists()
        for gone in ("etc/ssh/ssh_host_ed25519_key", "etc/ai/credentials/anthropic",
                     "etc/ai/client/goose-secret", "var/lib/systemd/random-seed"):
            assert not (r / gone).exists(), gone
        assert (r / "etc/machine-id").read_text() == ""
        assert (r / "etc/NetworkManager/system-connections/hem.nmconnection").exists()

        # Users: live gone, felix in the right groups with the password, root locked.
        passwd = (r / "etc/passwd").read_text()
        assert "\nlive:" not in passwd and "felix:x:" in passwd and "Felix Arvid" in passwd
        group = (r / "etc/group").read_text()
        for g in ("wheel", "audio", "video", "ai-users"):
            line = next(x for x in group.splitlines() if x.startswith(g + ":"))
            assert line.split(":")[3].split(",") == ["felix"], line
        shadow = {x.split(":")[0]: x.split(":")[1]
                  for x in (r / "etc/shadow").read_text().splitlines()}
        assert shadow["root"].startswith("!")
        salt = shadow["felix"].split("$")[2]
        assert shadow["felix"] == _sh("openssl", "passwd", "-6", "-salt", salt, "-stdin",
                                      input="rätt häst batteri\n").strip()
        rule = r / "etc/sudoers.d/10-ai-install-wheel"
        assert oct(rule.stat().st_mode & 0o777) == "0o440" and "%wheel ALL" in rule.read_text()

        # fstab, host name, time zone.
        uuid = _sh("blkid", "-s", "UUID", "-o", "value", rootp).strip()
        fstab = (r / "etc/fstab").read_text()
        assert f"UUID={uuid}  /            btrfs  subvol=@," in fstab
        assert (r / "etc/hostname").read_text() == "legion\n"
        assert os.readlink(r / "etc/localtime") == "../usr/share/zoneinfo/Europe/Stockholm"

        # GRUB: on the ESP's fallback path, with a config that boots by PARTUUID.
        cfg = (r / "boot/grub/grub.cfg").read_text()
        partuuid = _sh("blkid", "-s", "PARTUUID", "-o", "value", rootp).strip()
        assert f"root=PARTUUID={partuuid}" in cfg and f"--set=root {uuid}" in cfg
    finally:
        subprocess.run(["umount", str(top)], capture_output=True)
    if fake_esp:
        assert (fake_esp / "EFI/BOOT/BOOTX64.EFI").is_file()
    else:
        efi = tmp / "efi"
        _mount(esp, efi)
        try:
            assert (efi / "EFI/BOOT/BOOTX64.EFI").is_file()
        finally:
            subprocess.run(["umount", str(efi)], capture_output=True)

    # The source is as it was: no snapshots left on the live USB.
    assert ".ai-install" not in _sh("btrfs", "subvolume", "list", str(machine["top"]))


def test_a_failed_install_unmounts_everything(machine, monkeypatch):
    _esp_without_vfat(machine, monkeypatch)
    o = Options(disk=machine["disk"], user="felix", hostname="legion", password="x",
                swap=256 << 20, source=machine["source"], min_size=GIB, nvram=False,
                allow_loop=True, timezone="Mars/Olympus")
    out = io.StringIO()
    with pytest.raises(InstallError, match="time zone"):
        installer.install(o, installer.Progress(True, out), settle=_settle)
    assert machine["disk"] not in _sh("findmnt", "-rn", "-o", "SOURCE")
    assert not any(Path("/run").glob("ai-install-*"))
    assert ".ai-install" not in _sh("btrfs", "subvolume", "list", str(machine["top"]))


GREETER = """[terminal]
vt = 1

[default_session]
command = "cosmic-comp cosmic-greeter"
user = "cosmic-greeter"
"""


def _as_built(top: Path) -> None:
    """The fake live system turned into what the build list leaves behind:
    no live user, no manifest, the greeter's own configuration."""
    r = top / "@"
    keep = lambda text: "".join(x + "\n" for x in text.splitlines()  # noqa: E731
                                if not x.startswith("live:"))
    (r / "etc/passwd").write_text(keep(PASSWD))
    (r / "etc/group").write_text(keep(GROUP).replace(":live\n", ":\n"))
    (r / "etc/shadow").write_text(keep(SHADOW))
    (r / "etc/gshadow").write_text(keep((r / "etc/gshadow").read_text()))
    for rel in ("etc/greetd/live-autologin.toml", "etc/polkit-1/rules.d/49-ai-live.rules",
                installer.MANIFEST):
        (r / rel).unlink()
    (r / installer.GREETER).write_text(GREETER)
    (r / "opt/ai/venv/bin").mkdir(parents=True)
    (r / "opt/ai/venv/bin/ai-install").write_text("#!/bin/sh\n")
    (r / "usr/sbin").mkdir(parents=True)
    (r / "sources").mkdir()
    (r / "sources/gcc-15.2.0.tar.xz").write_text("big")


def test_live_usb_and_an_installation_from_it(machine, monkeypatch, tmp_path):
    _esp_without_vfat(machine, monkeypatch)
    _as_built(machine["top"])
    stick, disk = machine["stick"], machine["disk"]

    # 1. The live USB, from the built system (on the build computer).
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    assert installer.main(["--json", "live", "--source", machine["source"], "--disk", stick,
                           "--erase", stick]) == 1, "a loop device is not a disk"
    o = Options(disk=stick, hostname="ai-live", source=machine["source"], live=True,
                grub_chroot=True, nvram=False, min_size=GIB, allow_loop=True)
    installer.install(o, installer.Progress(True, io.StringIO()), settle=_settle)
    table = json.loads(_sh("sfdisk", "-J", stick))["partitiontable"]
    assert [p.get("name") for p in table["partitions"]] == ["EFI", "ai-live"]
    assert not Path("/dev", Path(stick).name + "p3").exists()

    live = tmp_path / "live"
    _mount(installer.part(stick, 2), live, "subvol=@")
    try:
        assert "swap" not in (live / "etc/fstab").read_text()
        assert not (live / "sources").exists(), "the book's source archives came along"
        assert (live / "etc/hostname").read_text() == "ai-live\n"
        shadow = {x.split(":")[0]: x.split(":")[1]
                  for x in (live / "etc/shadow").read_text().splitlines()}
        salt = shadow["live"].split("$")[2]
        assert shadow["live"] == _sh("openssl", "passwd", "-6", "-salt", salt, "-stdin",
                                     input="live\n").strip(), "the live user's password is live"
        assert shadow["root"].startswith("!")
        assert "NOPASSWD" in (live / installer.LIVE_SUDOERS).read_text()
        assert 'subject.user == "live"' in (live / installer.LIVE_POLKIT).read_text()
        greeter = (live / installer.GREETER).read_text()
        assert greeter.startswith(GREETER) and "[initial_session]" in greeter
        assert 'user = "live"' in greeter
        assert os.readlink(live / installer.LIVE_LINK) == "/opt/ai/venv/bin/ai-install"
        assert (live / installer.LIVE_AUTOSTART).is_file()
        manifest = json.loads((live / installer.MANIFEST).read_text())
        assert set(manifest["remove"]) == {installer.LIVE_SUDOERS, installer.LIVE_POLKIT,
                                           installer.LIVE_DESKTOP, installer.LIVE_AUTOSTART,
                                           installer.LIVE_LINK, installer.LIVE_GROW,
                                           f"{installer.LIVE_DIR}/grow",
                                           installer.LIVE_GROW_WANTS, *installer.LIVE_IDLE}
        assert all((live / rel).read_text() == "None" for rel in installer.LIVE_IDLE)
        assert manifest["users"] == ["live"]
        grub = (live / "boot/grub/grub.cfg").read_text()
        partuuid = _sh("blkid", "-s", "PARTUUID", "-o", "value",
                       installer.part(stick, 2)).strip()
        assert f"root=PARTUUID={partuuid} rootwait" in grub and "resume=" not in grub
        assert "(live)" in grub

        # 2. Started from the stick: install onto the computer's disk.
        o = Options(disk=disk, user="felix", hostname="legion", password="pw",
                    swap=256 << 20, source=str(live), min_size=GIB, nvram=False,
                    allow_loop=True)
        installer.install(o, installer.Progress(False, io.StringIO()), settle=_settle)
    finally:
        subprocess.run(["umount", str(live)], capture_output=True)

    new = tmp_path / "new"
    _mount(installer.part(disk, 3), new, "subvol=@")
    try:
        for rel in (installer.LIVE_SUDOERS, installer.LIVE_POLKIT, installer.LIVE_DESKTOP,
                    installer.LIVE_AUTOSTART, installer.LIVE_LINK, installer.LIVE_GROW,
                    installer.LIVE_GROW_WANTS, installer.LIVE_DIR, *installer.LIVE_IDLE):
            assert not (new / rel).exists() and not (new / rel).is_symlink(), rel
        assert (new / installer.GREETER).read_text() == GREETER
        assert "\nlive:" not in (new / "etc/passwd").read_text()
        assert "live" not in (new / "etc/group").read_text()
        assert "felix:x:" in (new / "etc/passwd").read_text()
        assert "(live)" not in (new / "boot/grub/grub.cfg").read_text()
        assert (new / "opt/ai/venv/bin/ai-install").exists(), "the agent itself stays"
    finally:
        subprocess.run(["umount", str(new)], capture_output=True)


def test_stay_awake_holds_the_lock_only_while_installing(tmp_path, monkeypatch):
    log = tmp_path / "log"
    fake = tmp_path / "systemd-inhibit"
    fake.write_text(f'#!/bin/sh\necho "start $*" >> {log}\ncat\necho slut >> {log}\n')
    fake.chmod(0o755)
    monkeypatch.setitem(installer.ENV, "PATH", f"{tmp_path}:{installer.ENV['PATH']}")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    with pytest.raises(installer.InstallError):
        with installer._stay_awake():
            for _ in range(100):
                if log.exists():
                    break
                time.sleep(0.05)
            assert log.read_text().startswith("start --what=sleep:shutdown:handle-lid-switch")
            assert "slut" not in log.read_text()
            raise installer.InstallError("the disk is broken")
    assert log.read_text().endswith("slut\n")
    monkeypatch.setitem(installer.ENV, "PATH", str(tmp_path / "tom"))
    monkeypatch.setenv("PATH", str(tmp_path / "tom"))
    with installer._stay_awake():       # no systemd-inhibit: installs anyway
        pass
