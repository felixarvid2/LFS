#!/usr/bin/bash
# Efter lfs.py (kapitel 5-8), före blfs.py: kapitel 9 med svenska
# inställningar, det här repot i /usr/src/ai-native-lfs, lpkg, och LFS-paketen
# registrerade. Körs på byggdatorn. Går att köra igen.
#   sudo ISO_ARBETE=/plats tools/iso/grund.sh
set -euo pipefail
har=$(cd "$(dirname "$0")" && pwd)
source "$har/miljo.sh"
repo=$(cd "$har/../.." && pwd)
[ "$(id -u)" = 0 ] || { echo "kör med sudo" >&2; exit 1; }
mountpoint -q "$LFS/proc" || { echo "kör forbered.sh först" >&2; exit 1; }

# Nätet under bygget. slut.sh gör resolv.conf till systemd-resolveds igen.
rm -f "$LFS/etc/resolv.conf"
cp -L /etc/resolv.conf "$LFS/etc/resolv.conf"
# Står byggdatorn bakom en proxy med eget certifikat (BYGG_CA) används det
# under bygget. Det ligger i /sources, som inte är med i avbilden.
[ -z "${BYGG_CA:-}" ] || install -m 644 "$BYGG_CA" "$LFS/sources/bygg-ca.crt"

install -d "$LFS/sources/lpkg" "$LFS/sources/cargo"
install -d -m 1777 "$LFS/sources/tmp"

mal=$LFS/usr/src/ai-native-lfs
if [ ! -d "$mal" ]; then
    git clone -q "$repo" "$mal"
    # Datorn ska följa main, inte grenen som ISO-filen byggdes från.
    git -C "$mal" checkout -q -B main
    git -C "$mal" config branch.main.remote origin
    git -C "$mal" config branch.main.merge refs/heads/main
    git -C "$mal" remote set-url origin "${REPO_URL:-https://github.com/felixarvid2/LFS.git}"
    chown -R 0:0 "$mal"
fi
ln -sfn ../src/ai-native-lfs/lpkg/lpkg.py "$LFS/usr/bin/lpkg"
mkdir -p "$LFS/etc/profile.d"
echo 'export LPKG_RECIPES=/usr/src/ai-native-lfs/recipes' > "$LFS/etc/profile.d/lpkg.sh"
# Program som användaren installerar åt sig själv, till exempel Claude Code. Sist
# i PATH, så att de aldrig tar över ett systemkommando.
cat > "$LFS/etc/profile.d/local-bin.sh" << 'SLUT'
[ "$(id -u)" = 0 ] || export PATH="$PATH:$HOME/.local/bin"
SLUT

echo ai-lfs > "$LFS/etc/hostname"
cat > "$LFS/etc/hosts" <<'SLUT'
127.0.0.1 localhost
127.0.1.1 ai-lfs
::1       localhost ip6-localhost ip6-loopback
ff02::1   ip6-allnodes
ff02::2   ip6-allrouters
SLUT
printf 'KEYMAP=sv-latin1\nFONT=Lat2-Terminus16\n' > "$LFS/etc/vconsole.conf"
echo 'LANG=sv_SE.UTF-8' > "$LFS/etc/locale.conf"
echo 13.1-systemd > "$LFS/etc/lfs-release"
cat > "$LFS/etc/lsb-release" <<'SLUT'
DISTRIB_ID="Linux From Scratch"
DISTRIB_RELEASE="13.1-systemd"
DISTRIB_CODENAME="ai-native"
DISTRIB_DESCRIPTION="Linux From Scratch"
SLUT
cat > "$LFS/etc/os-release" <<'SLUT'
NAME="Linux From Scratch"
VERSION="13.1-systemd"
ID=lfs
PRETTY_NAME="Linux From Scratch 13.1-systemd"
VERSION_CODENAME="ai-native"
HOME_URL="https://www.linuxfromscratch.org/lfs/"
RELEASE_TYPE="stable"
SLUT
# Kommandona ur boken, 9.8 och 9.9
HAR=$har python3 - "$BOK" "$LFS" <<'SLUT'
import os, subprocess, sys
sys.path.insert(0, os.environ["HAR"])
from bok import las
for sida in ("inputrc", "etcshells"):
    text = las(f"{sys.argv[1]}/chapter09/{sida}.html").block[0][1]
    subprocess.run(["chroot", sys.argv[2], "/bin/bash", "-e"], input=text, text=True, check=True)
SLUT
chroot "$LFS" /usr/bin/env -i HOME=/root PATH=/usr/bin:/usr/sbin \
    LPKG_RECIPES=/usr/src/ai-native-lfs/recipes /bin/bash -e <<'SLUT'
systemctl disable systemd-networkd-wait-online
/usr/src/ai-native-lfs/lpkg/adopt-lfs.sh
SLUT
echo "Klart: kapitel 9 och lpkg"
