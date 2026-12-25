#!/usr/bin/env python3
"""Bygger LFS-basen (bokens kapitel 5-9) i $LFS, med bokens egna kommandon.

    lfs.py lista                 vad som ska byggas, och vad som är klart
    lfs.py skript KAPITEL/SIDA   visar skriptet som körs för ett paket
    lfs.py bygg [--till NAMN]    bygger vidare där det slutade

Boken läses ur $BOK (13.1-systemd). Det som skiljer sig från boken står här
nedanför och ingen annanstans. Testerna körs bara för GMP, MPFR och MPC.
"""
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from bok import las

LFS = Path(os.environ.get("LFS", "/mnt/lfs"))
BOK = Path(os.environ["BOK"])
LOGG = Path(os.environ["LOGG"])
KLAR = LFS / "var/lib/iso-bygg"
JOBB = os.environ.get("JOBB", str(os.cpu_count()))

# Block som inte körs: tester, valfria delar, och steg för uppgraderingar.
HOPPA = {
    "05/glibc": range(9, 16),
    "07/createfiles": [5], "07/cleanup": [3, 4, 5],
    "08/glibc": [5, 6, 9, 10, 11, 12, 16, 19, 20],
    "08/libxcrypt": [5], "08/ncurses": [6],
    "08/gmp": [0, 5], "08/binutils": [3, 4],
    "08/gawk": [3], "08/gcc": [4, 5, 6], "08/sed": [2], "08/bash": [2, 3, 5],
    "08/systemd": [3], "08/coreutils": [3, 4, 5, 6, 7], "08/findutils": [2],
    "08/make": [2], "08/procps-ng": [2], "08/util-linux": [2, 3],
    "08/vim": [3, 4, 9], "08/shadow": [10], "08/texinfo": [4, 5],
    # 32-bitars EFI behövs inte på laptopen.
    "08/grub": [9, 10, 11, 12],
}
TEST = re.compile(r"^\s*((\w+=\S+\s+)*(make|ninja|meson)(\s+-\S+)*\s+(check\S*|test\S*)(\s|$)"
                  r"|python3 -m venv .*\btestenv\b)")
KOR_TEST = {"08/gmp", "08/mpfr", "08/mpc"}

# (sida, block, från, till): ändringar i ett block.
BYT = [
    ("08/glibc", 15, "localedef -i ta_IN", "localedef -i sv_SE -f UTF-8 sv_SE.UTF-8\nlocaledef -i ta_IN"),
    # Annars anpassas biblioteken till byggdatorns processor (boken, 8.23 och 8.51).
    ("08/gmp", 2, "./configure --prefix=/usr", "./configure --host=none-linux-gnu --prefix=/usr"),
    ("08/libffi", 0, "--with-gcc-arch=native", "--with-gcc-arch=x86-64"),
    ("08/groff", 0, "<paper_size>", "A4"),
    # Skript och länkskript i listan är inte ELF. Boken räknar med felen.
    ("08/stripping", 0, "* ) strip --strip-unneeded $i",
     "* ) strip --strip-unneeded $i 2> /dev/null || true"),
]
# Körs sist i paketets skript.
TILL = {
    "08/glibc": "ln -sfv /usr/share/zoneinfo/Europe/Stockholm /etc/localtime",
    "08/bash": "bash --version | head -n 1",
}
KALLA = {  # sida -> tarboll, när namnet inte går att gissa
    "gcc-libstdc++": "gcc-", "libelf": "elfutils-", "sqlite": "sqlite-autoconf-",
    "tcl": "tcl8", "expect": "expect5", "linux-headers": "linux-",
    "man-pages": "man-pages-6", "dbus": "dbus-", "vim": "vim-", "perl": "perl-5",
    "systemd": "systemd-261", "flit-core": "flit_core-", "util-linux": "util-linux-",
    "binutils-pass1": "binutils-", "binutils-pass2": "binutils-",
    "gcc-pass1": "gcc-", "gcc-pass2": "gcc-", "e2fsprogs": "e2fsprogs-",
    "Python": "Python-3", "pkgconf": "pkgconf-",
}
INGEN_KALLA = {"changingowner", "creatingdirs", "createfiles", "cleanup", "stripping"}
UTELAMNA = {"introduction", "kernfs", "chroot", "pkgmgt", "aboutdebug"}


def sidor(kap: str) -> list[str]:
    index = BOK / f"chapter{kap}/chapter{kap}.html"
    ut = []
    for href, _ in las(index).lankar:
        m = re.fullmatch(r"([\w+.-]+)\.html", href)
        if m and m[1] not in UTELAMNA and not m[1].startswith("chapter") and m[1] not in ut:
            if (BOK / f"chapter{kap}/{m[1]}.html").exists():
                ut.append(m[1])
    return ut


def alla() -> list[str]:
    return [f"{k}/{s}" for k in ("05", "06", "07", "08") for s in sidor(k)]


def tarboll(sida: str) -> str:
    prefix = KALLA.get(sida, sida + "-").lower()
    kand = [p.name for p in (LFS / "sources").iterdir()
            if p.name.lower().startswith(prefix)
            and re.search(r"\.(tar\.\w+|tgz)$", p.name)
            and not re.search(r"html|docs|man-pages-261", p.name)]
    if len(kand) != 1:
        raise SystemExit(f"{sida}: hittar inte en enda tarboll för {prefix}: {kand}")
    return kand[0]


def skript(mal: str) -> str:
    kap, sida = mal.split("/")
    s = las(BOK / f"chapter{kap}/{sida}.html")
    if not s.block:
        raise SystemExit(f"{mal}: inga kommandon i boken")
    delar = []
    for i, (_, text) in enumerate(s.block):
        if i in HOPPA.get(mal, ()) or (TEST.match(text) and mal not in KOR_TEST):
            continue
        for m, j, a, b in BYT:
            if m == mal and j == i:
                if a not in text:
                    raise SystemExit(f"{mal} [{i}]: {a!r} finns inte i boken längre")
                text = text.replace(a, b, 1)
        if re.search(r"<\w+>", text) and "<<" not in text:
            raise SystemExit(f"{mal} [{i}]: ej ifyllt: {text[:80]}")
        delar.append(f"# boken, {mal} block {i}\n{text}")
    if mal in TILL:
        delar.append(TILL[mal])
    huvud = "set -e -o pipefail\nshopt -u expand_aliases\n"
    if sida in INGEN_KALLA:
        return huvud + "\n".join(delar) + "\n"
    t = tarboll(sida)
    rot = "/sources" if kap in ("07", "08") else "$LFS/sources"
    return (f"{huvud}cd {rot}\nrm -rf bygg-{sida}\nmkdir bygg-{sida}\ncd bygg-{sida}\n"
            # Boken packar upp andra tarbollar med ../namn
            f"find {rot} -maxdepth 1 -type f -exec ln -s {{}} . \\;\n"
            f"tar -xf {t}\ncd \"$(find . -mindepth 1 -maxdepth 1 -type d | head -n 1)\"\n"
            + "\n".join(delar) + f"\ncd {rot}\nrm -rf bygg-{sida}\n")


def kor(mal: str) -> None:
    kap = mal[:2]
    logg = LOGG / (mal.replace("/", "-") + ".log")
    if kap in ("05", "06"):
        argv = ["su", "lfs", "-c",
                f"env -i HOME=/home/lfs TERM=dumb LFS={LFS} LC_ALL=POSIX "
                f"LFS_TGT=$(uname -m)-lfs-linux-gnu PATH={LFS}/tools/bin:/usr/bin "
                f"CONFIG_SITE={LFS}/usr/share/config.site MAKEFLAGS=-j{JOBB} "
                "/bin/bash +h -s"]
    elif mal == "07/changingowner":
        argv = ["env", f"LFS={LFS}", "/bin/bash", "-s"]
    else:
        argv = chroot()
    start = time.time()
    with logg.open("w") as f:
        # Skriptet läses från en fil: program i det får inte äta upp stdin.
        fil = LFS / "sources/.skript"
        fil.write_text(skript(mal))
        fil.chmod(0o644)
        plats = "/sources/.skript" if argv[0] == "chroot" else str(fil)
        argv = [a.replace("/bin/bash +h -s", f"/bin/bash +h {plats}") for a in argv]
        if argv[-1] == "-s":
            argv[-1] = plats
        r = subprocess.run(argv, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    tid = int(time.time() - start)
    if r.returncode:
        print(f"FEL  {mal} ({tid} s), se {logg}", flush=True)
        print("".join(logg.read_text(errors="replace").splitlines(True)[-15:]))
        raise SystemExit(1)
    (KLAR / mal.replace("/", "-")).write_text(f"{tid}\n")
    print(f"ok   {mal} ({tid} s)", flush=True)


def chroot(*extra: str) -> list[str]:
    return ["chroot", str(LFS), "/usr/bin/env", "-i", "HOME=/root", "TERM=dumb",
            "PATH=/usr/bin:/usr/sbin", f"MAKEFLAGS=-j{JOBB}", f"NINJAJOBS={JOBB}",
            f"TESTSUITEFLAGS=-j{JOBB}", *extra, "/bin/bash", "+h", "-s"]


def main() -> None:
    kmd = sys.argv[1] if len(sys.argv) > 1 else "lista"
    if kmd == "skript":
        print(skript(sys.argv[2]))
        return
    KLAR.mkdir(parents=True, exist_ok=True)
    if not (KLAR / "07-changingowner").exists():
        # Till dess installerar användaren lfs, som måste få skriva i var/lib.
        subprocess.run(["chown", "lfs", LFS / "var/lib"], check=True)
    LOGG.mkdir(parents=True, exist_ok=True)
    kvar = [m for m in alla() if not (KLAR / m.replace("/", "-")).exists()]
    if kmd == "lista":
        print(f"{len(alla()) - len(kvar)} klara, {len(kvar)} kvar:", *map(shlex.quote, kvar))
        for m in kvar:
            skript(m)
        return
    sist = sys.argv[3] if len(sys.argv) > 3 else None
    for m in kvar:
        kor(m)
        if m == sist:
            break
    print("KLART", flush=True)


if __name__ == "__main__":
    main()
