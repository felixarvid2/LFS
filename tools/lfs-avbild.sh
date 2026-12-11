#!/usr/bin/bash
# LFS byggs i en avbildsfil på byggdatorn (Pop!_OS), inte på en egen
# partition, och blir sedan ett live-USB-minne som installerar sig själv.
# Se docs/installation.md.
#
#   sudo tools/lfs-avbild.sh skapa FIL [STORLEK]   ny avbild (gles fil, 200G om inget anges),
#                                                  monterad på $LFS
#   sudo tools/lfs-avbild.sh montera FIL           montera igen, t.ex. efter omstart
#   sudo tools/lfs-avbild.sh avmontera             avmontera $LFS och allt under den
#   sudo tools/lfs-avbild.sh usb FIL /dev/sdX      gör live-USB-minnet (raderar /dev/sdX)
#
# $LFS är /mnt/lfs om inget annat anges, som i boken. Avbilden är ett btrfs
# med samma subvolymer som en installation: @, @home och @snapshots, och i @
# var/log och var/cache. Den startas aldrig själv: ai-install kopierar den
# till USB-minnet med btrfs send/receive, så den behöver inga partitioner.
set -euo pipefail

LFS=${LFS:-/mnt/lfs}
repo=$(cd "$(dirname "$0")/.." && pwd)
opts=noatime,compress=zstd

die() { echo "lfs-avbild: $*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "kör med sudo"

monterad() { findmnt -rn -M "$LFS" >/dev/null 2>&1; }

montera() {
    local fil=$1
    [ -f "$fil" ] || die "$fil finns inte"
    monterad && die "$LFS är redan monterad (avmontera först)"
    mkdir -p "$LFS"
    mount -o "loop,subvol=@,$opts" "$fil" "$LFS"
    echo "Monterad: $fil (@) på $LFS"
}

skapa() {
    local fil=$1 storlek=${2:-200G} top
    [ -e "$fil" ] && die "$fil finns redan"
    monterad && die "$LFS är redan monterad (avmontera först)"
    truncate -s "$storlek" "$fil"
    chmod 0600 "$fil"
    mkfs.btrfs -q -L lfs-bygge "$fil"
    # Toppnivån monteras bara under en katalog som ingen annan kan läsa.
    top=$(mktemp -d /run/lfs-avbild.XXXXXX)
    mount -o "loop,$opts" "$fil" "$top"
    btrfs -q subvolume create "$top/@" "$top/@home" "$top/@snapshots"
    mkdir -p "$top/@/var"
    btrfs -q subvolume create "$top/@/var/log" "$top/@/var/cache"
    umount "$top"
    rmdir "$top"
    montera "$fil"
    echo "Klar. Fortsätt med boken, kapitel 2.6 (variabeln LFS) och 3."
}

avmontera() {
    monterad || { echo "$LFS är inte monterad"; return 0; }
    # Bokens chroot binder /dev, /proc, /sys och /run under $LFS.
    umount -R "$LFS"
    echo "Avmonterad: $LFS"
}

usb() {
    local fil=$1 disk=$2
    [ -b "$disk" ] || die "$disk är ingen blockenhet"
    if ! monterad; then
        montera "$fil"
    fi
    [ -e "$LFS/boot/vmlinuz-ai" ] || die "$LFS/boot/vmlinuz-ai saknas: bygg kerneln först (fas 2)"
    # GRUB installeras med LFS-systemets egen grub-install (i chroot).
    [ -x "$LFS/usr/sbin/grub-install" ] || [ -x "$LFS/usr/bin/grub-install" ] ||
        die "GRUB saknas i $LFS: bygg det först (fas 2)"
    lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINTS "$disk"
    if [ -t 0 ]; then
        read -r -p "Allt på $disk raderas. Skriv JA för att fortsätta: " svar
        [ "$svar" = JA ] || die "avbrutet"
    else
        [ "${LFS_AVBILD_JA:-}" = "$disk" ] || die "ingen terminal att fråga i: sätt LFS_AVBILD_JA=$disk"
    fi
    PYTHONPATH="$repo/agent/src" python3 -m ai_agent.installer live \
        --source "$LFS" --disk "$disk" --erase "$disk"
}

case "${1:-}" in
    skapa) [ $# -ge 2 ] || die "användning: skapa FIL [STORLEK]"; skapa "$2" "${3:-}" ;;
    montera) [ $# -eq 2 ] || die "användning: montera FIL"; montera "$2" ;;
    avmontera) avmontera ;;
    usb) [ $# -eq 3 ] || die "användning: usb FIL /dev/sdX"; usb "$2" "$3" ;;
    *) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
