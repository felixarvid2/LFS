#!/usr/bin/bash
# Startar ISO-filen i qemu som ett USB-minne, med en tom disk att installera på.
#   tools/iso/prova-iso.sh ai-native-lfs.iso [KATALOG]
# Kräver qemu-system-x86, qemu-utils och ovmf.
# Minnet får ett överlägg, så filen ändras inte. Styr maskinen genom uttaget
# KATALOG/monitor (screendump, sendkey), och läs konsolen i KATALOG/seriell.log.
# QEMU_MER: fler flaggor till qemu.
set -euo pipefail
iso=$(readlink -f "$1"); d=${2:-./iso-prov}
mkdir -p "$d"; cd "$d"
[ -e minne.qcow2 ] || qemu-img create -q -f qcow2 -b "$iso" -F raw minne.qcow2 32G
[ -e disk.img ] || truncate -s 80G disk.img
[ -e vars.fd ] || cp /usr/share/OVMF/OVMF_VARS_4M.fd vars.fd
# Utan KVM: qemu 8.2 emulerar vpgatherdd (AVX2) fel ibland, och läser 2 GB ifrån
# adressen i registren. Mesas mjukvaruritning använder den, så skrivbordet kraschar.
acc=tcg,thread=multi; cpu=max,-avx2
[ -w /dev/kvm ] && { acc=kvm; cpu=host; }
usb=(-drive if=none,id=minne,file=minne.qcow2,format=qcow2
     -device usb-storage,bus=xhci.0,drive=minne,removable=on,bootindex=1)
# UTAN_MINNE=1: starta det installerade systemet.
[ -n "${UTAN_MINNE:-}" ] && usb=()
exec qemu-system-x86_64 -machine q35 -accel "$acc" -cpu "$cpu" -smp "${CPU:-4}" -m "${MINNE:-6G}" \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file=vars.fd \
    -device qemu-xhci,id=xhci "${usb[@]}" -device usb-tablet,bus=xhci.0 \
    -drive if=none,id=disk,file=disk.img,format=raw,cache=unsafe \
    -device nvme,drive=disk,serial=prov,bootindex=2 \
    -device virtio-net-pci,netdev=n -netdev user,id=n \
    ${QEMU_MER:-} \
    -vga std -display none -serial file:seriell.log -monitor unix:monitor,server,nowait
