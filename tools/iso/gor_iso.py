#!/usr/bin/env python3
"""Gör ISO-filen: live-systemet ur $LFS, att skriva till ett USB-minne.

    sudo -E tools/iso/gor_iso.py UT.iso      (efter slut.sh)

Filen är en GPT-disk med samma innehåll som `tools/lfs-avbild.sh usb` gör
direkt på ett minne: en EFI-partition med GRUB och roten i btrfs, gjorda av
`ai-install live`. I utrymmet före den första partitionen ligger ett litet
ISO 9660-filsystem med en läs-mig-fil och en startpost (El Torito) som pekar
på EFI-partitionen, så att program som skriver USB-minnen känner igen filen.
Roten är inte större än innehållet. Den växer till hela minnet vid första
starten (ai-live-grow.service).

En cd eller en virtuell cd-läsare duger inte: kerneln har ingen initramfs
och hittar bara roten på en disk. Koppla in filen som disk i en virtuell
maskin.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "agent/src"))
from ai_agent import installer  # noqa: E402

LFS = os.environ.get("LFS", "/mnt/lfs")
MIB, GIB = 1 << 20, 1 << 30
ESP = 64 * MIB
SEKTOR = 512
LAS_MIG = """AI-native LFS, live-system och installation

Skriv filen till ett USB-minne på minst 32 GB (allt på minnet raderas):
  sudo dd if=FILEN.iso of=/dev/sdX bs=4M conv=fsync status=progress
eller med Popsicle eller balenaEtcher. Starta datorn från minnet (F12 på en
Lenovo) med Secure Boot av. Användaren heter live, lösenordet är live.
https://github.com/felixarvid2/LFS/blob/main/docs/installation.md
"""


def run(*argv, **kw) -> str:
    r = subprocess.run([str(a) for a in argv], text=True, capture_output=True, **kw)
    if r.returncode:
        raise SystemExit(f"{' '.join(map(str, argv))}: {r.stderr.strip()}")
    return r.stdout


def noder(loop: str, stopp: threading.Event) -> None:
    """I en container utan udev kommer partitionernas noder inte av sig själva."""
    namn = Path(loop).name
    while not stopp.wait(0.2):
        for p in Path("/sys/class/block", namn).glob(f"{namn}p*"):
            dev = Path("/dev", p.name)
            if not dev.exists():
                try:
                    a, b = map(int, (p / "dev").read_text().split(":"))
                    os.mknod(dev, 0o600 | 0o060000, os.makedev(a, b))
                except OSError:
                    pass


def krymp(rot: str) -> int:
    """Krymper btrfs till innehållet plus lite luft. Ger storleken i byte."""
    with tempfile.TemporaryDirectory(dir="/run") as m:      # 0700
        run("mount", "-o", "subvolid=5,compress=zstd", rot, m)
        try:
            run("btrfs", "balance", "start", "-dusage=70", m)
            for extra in (512 * MIB, GIB, 2 * GIB, 4 * GIB):
                minst = int(run("btrfs", "inspect-internal", "min-dev-size", m).split()[0])
                mal = (minst + extra + MIB - 1) // MIB * MIB
                r = subprocess.run(["btrfs", "filesystem", "resize", str(mal), m],
                                   capture_output=True, text=True)
                if r.returncode == 0:
                    return mal
            raise SystemExit(f"btrfs resize: {r.stderr.strip()}")
        finally:
            run("umount", m)


def iso_huvud(fil: Path, esp_start: int) -> None:
    """Lägger ISO 9660 mellan GPT-tabellen (till 17 KiB) och första partitionen."""
    with tempfile.TemporaryDirectory() as t:
        d = Path(t, "d")
        d.mkdir()
        (d / "LAS-MIG.txt").write_text(LAS_MIG)
        (d / "efi.img").write_bytes(bytes(2048))
        run("xorriso", "-as", "mkisofs", "-V", "AI_LFS_LIVE", "-J", "-R", "-no-pad",
            "-o", Path(t, "l.iso"), "-e", "efi.img", "-no-emul-boot", d)
        iso = bytearray(Path(t, "l.iso").read_bytes())
    if len(iso) > esp_start:
        raise SystemExit("ISO-huvudet får inte plats före EFI-partitionen")
    katalog = struct.unpack_from("<I", iso, 17 * 2048 + 0x47)[0] * 2048
    if iso[17 * 2048 + 1:17 * 2048 + 6] != b"CD001" or iso[katalog + 1] != 0xEF \
            or iso[katalog + 32] != 0x88:
        raise SystemExit("hittar inte EFI-startposten i ISO-huvudet")
    # Startposten: 1 sektor betyder "till slutet" i UEFI. Adressen är i 2 KiB.
    struct.pack_into("<HI", iso, katalog + 32 + 6, 1, esp_start // 2048)
    storlek = fil.stat().st_size // 2048
    iso[16 * 2048 + 80:16 * 2048 + 88] = struct.pack("<I", storlek) + struct.pack(">I", storlek)
    with fil.open("r+b") as f:
        f.seek(16 * 2048)
        f.write(iso[16 * 2048:])


def main() -> None:
    if len(sys.argv) != 2 or os.geteuid():
        raise SystemExit(__doc__)
    ut = Path(sys.argv[1]).resolve()
    if ut.exists():
        raise SystemExit(f"{ut} finns redan")
    for p in ("boot/vmlinuz-ai", "usr/sbin/grub-install", "opt/ai/venv/bin/ai-install"):
        if not Path(LFS, p).exists():
            raise SystemExit(f"{LFS}/{p} saknas: bygget är inte klart")
    for prog in ("xorriso", "mkfs.vfat", "mkfs.btrfs", "sfdisk"):
        if not shutil.which(prog):
            raise SystemExit(f"{prog} saknas")
    storlek = installer._used_bytes(LFS) * 12 // 10 + ESP + 2 * GIB
    del_ = ut.with_name(ut.name + ".del")
    with del_.open("wb") as f:
        f.truncate(storlek // MIB * MIB)
    loop = run("losetup", "-f", "--show", del_).strip()
    stopp = threading.Event()
    threading.Thread(target=noder, args=(loop, stopp), daemon=True).start()
    try:
        o = installer.Options(disk=loop, hostname="ai-live", timezone="Europe/Stockholm",
                              source=LFS, live=True, grub_chroot=True, nvram=False,
                              min_size=GIB, allow_loop=True, esp_size=ESP)
        installer.install(o, installer.Progress(False))
        print("Krymper roten till innehållet", flush=True)
        rot = krymp(f"{loop}p2")
        tabell = {}
        for rad in run("sfdisk", "-d", loop).splitlines():
            if " : start=" in rad:
                falt = dict(x.strip().split("=", 1) for x in rad.split(" : ")[1].split(",") if "=" in x)
                tabell[rad.split()[0][-1]] = int(falt["start"]) * SEKTOR
        run("sfdisk", "--no-reread", "--force", "-N", "2", loop, input=f", {rot // SEKTOR}\n")
    finally:
        stopp.set()
        time.sleep(0.5)
        subprocess.run(["partx", "-d", loop], capture_output=True)
        run("losetup", "-d", loop)
        for p in Path("/dev").glob(f"{Path(loop).name}p*"):
            p.unlink()
    os.truncate(del_, tabell["2"] + rot + MIB)
    run("sfdisk", "--relocate", "gpt-bak-std", del_)
    iso_huvud(del_, tabell["1"])
    print(run("sfdisk", "--verify", del_).strip())
    del_.rename(ut)
    print(f"Klar: {ut} ({ut.stat().st_size / GIB:.1f} GiB)")


if __name__ == "__main__":
    main()
