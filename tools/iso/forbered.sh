#!/usr/bin/bash
# Förbereder bygget: avbilden, källkoden, användaren lfs och monteringarna.
# Går att köra igen, till exempel efter en omstart.
#   sudo ISO_ARBETE=/plats tools/iso/forbered.sh
set -euo pipefail
har=$(cd "$(dirname "$0")" && pwd)
source "$har/miljo.sh"
[ "$(id -u)" = 0 ] || { echo "kör med sudo" >&2; exit 1; }
mkdir -p "$KALLOR" "$LOGG"

if [ ! -e "$ISO_ARBETE/lfs.img" ]; then
    LFS=$LFS "$har/../lfs-avbild.sh" skapa "$ISO_ARBETE/lfs.img" "${AVBILD_STORLEK:-120G}"
elif ! findmnt -rn -M "$LFS" > /dev/null; then
    LFS=$LFS "$har/../lfs-avbild.sh" montera "$ISO_ARBETE/lfs.img"
fi
mount -o remount,discard=async "$LFS"

# Källkoden och byggkatalogerna ligger utanför avbilden.
mkdir -p "$LFS/sources"
mountpoint -q "$LFS/sources" || mount --bind "$KALLOR" "$LFS/sources"
if [ ! -e "$KALLOR/.klar" ]; then
    tar -C "$KALLOR" --strip-components=1 -xf "$KALLOR/lfs-packages-13.1.tar"
    (cd "$KALLOR" && md5sum --quiet -c "$BOK/md5sums")
    touch "$KALLOR/.klar"
fi

# Boken 4.2 och 4.3
mkdir -p "$LFS"/{etc,var,tools,lib64} "$LFS"/usr/{bin,lib,sbin}
for i in bin lib sbin; do [ -e "$LFS/$i" ] || ln -s "usr/$i" "$LFS/$i"; done
getent group lfs > /dev/null || groupadd lfs
id lfs > /dev/null 2>&1 || useradd -s /bin/bash -g lfs -m -k /dev/null lfs
if [ ! -e "$LFS/var/lib/iso-bygg/07-changingowner" ]; then
    chown lfs "$LFS"/{usr{,/*},var,etc,tools,lib64}
fi
chown lfs "$KALLOR"

# Boken 7.3. /run är en egen tmpfs, så att byggdatorns tjänster inte syns.
mkdir -p "$LFS"/{dev,proc,sys,run}
mountpoint -q "$LFS/dev" || mount --bind /dev "$LFS/dev"
mountpoint -q "$LFS/dev/pts" || mount -t devpts devpts -o gid=5,mode=0620 "$LFS/dev/pts"
mountpoint -q "$LFS/proc" || mount -t proc proc "$LFS/proc"
mountpoint -q "$LFS/sys" || mount -t sysfs sysfs "$LFS/sys"
mountpoint -q "$LFS/run" || mount -t tmpfs tmpfs "$LFS/run"
if [ -h "$LFS/dev/shm" ]; then
    install -d -m 1777 "$LFS$(realpath /dev/shm)"
else
    mountpoint -q "$LFS/dev/shm" || mount -t tmpfs -o nosuid,nodev tmpfs "$LFS/dev/shm"
fi
echo "Klart: $LFS"
