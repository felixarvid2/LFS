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
import re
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


def utan_vfat(loop: str) -> None:
    """En container kan sakna FAT i kerneln. Då går EFI-partitionen inte att
    montera, och grub-install vägrar. Samma sak görs med systemets egen
    grub-mkimage, och mtools skriver filen på partitionen."""
    if "vfat" in Path("/proc/filesystems").read_text():
        return
    if not shutil.which("mcopy"):
        raise SystemExit("mtools saknas (kerneln här har inte vfat)")
    esp, riktig = f"{loop}p1", installer.run

    def ersatt(argv, what, **kw):
        if argv[:3] == ["mount", "-o", "umask=0077"]:
            return riktig(["mount", "-t", "tmpfs", "esp", argv[-1]], what, **kw)
        if argv[0] != "chroot" or argv[2] != "grub-install":
            return riktig(argv, what, **kw)
        rot = Path(argv[1])
        shutil.copytree(rot / "usr/lib/grub/x86_64-efi", rot / "boot/grub/x86_64-efi",
                        dirs_exist_ok=True,
                        ignore=lambda _, namn: [n for n in namn if not n.endswith((".mod", ".lst"))])
        uuid = installer._uuid(f"{loop}p2")
        (rot / "boot/efi/tidig.cfg").write_text(
            f"search.fs_uuid {uuid} root\nset prefix=($root)/@/boot/grub\n")
        riktig(["chroot", str(rot), "grub-mkimage", "-O", "x86_64-efi", "-p", "/@/boot/grub",
                "-c", "/boot/efi/tidig.cfg", "-o", "/boot/efi/BOOTX64.EFI",
                "btrfs", "part_gpt", "fat", "search_fs_uuid", "normal", "configfile"], what)
        riktig(["mmd", "-i", esp, "::EFI", "::EFI/BOOT"], what)
        return riktig(["mcopy", "-i", esp, str(rot / "boot/efi/BOOTX64.EFI"), "::EFI/BOOT/"], what)

    installer.run = ersatt


def krymp(rot: str) -> int:
    """Krymper btrfs till innehållet plus lite luft. Ger storleken i byte."""
    with tempfile.TemporaryDirectory(dir="/run") as m:      # 0700
        run("mount", "-o", "subvolid=5,compress=zstd,discard", rot, m)

        def tal(namn: str) -> int:
            return int(re.search(rf"{namn}:\s+(\d+)",
                                 run("btrfs", "filesystem", "usage", "-b", m))[1])

        def packa(*filter_: str) -> None:
            r = subprocess.run(["btrfs", "balance", "start", *filter_, m],
                               capture_output=True, text=True)
            if r.returncode and "No space left" not in r.stderr:
                raise SystemExit(f"btrfs balance: {r.stderr.strip()}")

        def till(mal: int) -> bool:
            r = subprocess.run(["btrfs", "filesystem", "resize", str(mal // MIB * MIB), m],
                               capture_output=True, text=True)
            if re.search(rf"^\S+ {re.escape(m)} btrfs ro[ ,]", Path("/proc/mounts").read_text(),
                         re.M):
                raise SystemExit("btrfs låste filsystemet när det krymptes: gör om")
            return r.returncode == 0

        try:
            # Under 50 GB gör btrfs metadatablock på 256 MB i stället för 1 GB,
            # och varje block finns två gånger. Små block går att packa tätt.
            if tal("Device size") > 40 * GIB and not till(40 * GIB):
                raise SystemExit("btrfs resize till 40 GB misslyckades")
            packa("-dusage=90", "-musage=100")
            # Sedan i steg, med packning emellan: ett enda stort steg hittar
            # inte plats för det som ska flyttas. Under 768 MB luft kan platsen
            # ta slut mitt i flytten, och då låser btrfs filsystemet.
            while True:
                nu, golv = tal("Device size"), tal("Used") + 768 * MIB
                for steg in (16 * GIB, 4 * GIB, GIB, 768 * MIB, 512 * MIB, 256 * MIB):
                    if nu - steg >= golv and till(nu - steg):
                        break
                else:
                    return nu
                packa("-dusage=60")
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


def skriv_tabell(fil: Path, dump: list[str], rot: int) -> None:
    """Kortar filen efter roten och skriver partitionstabellen och ISO-huvudet."""
    # Kortas filen hamnar GPT-huvudets slut utanför den, och tabellen gäller
    # inte. Den skrivs på nytt, med samma id:n (root=PARTUUID i grub.cfg).
    rader = [r.split(" : ")[1] for r in dump if " : start=" in r]
    start = [int(re.search(r"start=\s*(\d+)", r)[1]) * SEKTOR for r in rader]
    partuuid = re.search(r"uuid=([\w-]+)", rader[1])[1]
    rader[1] = re.sub(r"size=\s*\d+", f"size={rot // SEKTOR}", rader[1])
    os.truncate(fil, start[1] + rot + MIB)
    huvud = [r for r in dump if ": " in r and " : " not in r]
    run("sfdisk", "--wipe", "never", "--wipe-partitions", "never", fil,
        input="\n".join(huvud + [""] + rader) + "\n")
    iso_huvud(fil, start[0])
    ny = run("sfdisk", "-d", fil)
    if "label: gpt" not in ny or f"uuid={partuuid}" not in ny:
        raise SystemExit(f"partitionstabellen blev fel:\n{ny}")
    print(run("sfdisk", "--verify", fil).strip())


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
    # Innehållet är komprimerat, men btrfs reserverar plats för det okomprimerade
    # medan det skrivs. Filen är gles och krymps efteråt, så ta till ordentligt.
    storlek = installer._used_bytes(LFS) * 4 + ESP + 4 * GIB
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
        utan_vfat(loop)
        installer.install(o, installer.Progress(False))
        print("Krymper roten till innehållet", flush=True)
        rot = krymp(f"{loop}p2")
        run("btrfs", "check", "--readonly", f"{loop}p2")
        dump = [r for r in run("sfdisk", "-d", loop).splitlines()
                if not r.startswith(("last-lba", "device"))]
    finally:
        stopp.set()
        time.sleep(0.5)
        subprocess.run(["partx", "-d", loop], capture_output=True)
        run("losetup", "-d", loop)
        for p in Path("/dev").glob(f"{Path(loop).name}p*"):
            p.unlink()
    skriv_tabell(del_, dump, rot)
    del_.rename(ut)
    print(f"Klar: {ut} ({ut.stat().st_size / GIB:.1f} GiB)")


if __name__ == "__main__":
    main()
