#!/usr/bin/bash
# Install the lpkg-built kernel (KV below) next to Pop!_OS as a ONE-TIME boot
# entry. The default boot entry is not changed: only the next boot uses it.
#
#   sudo bash /home/felix/lfs-provning/installera-kernel.sh
#   sudo reboot            # boots it once, the test runs by itself
#   (reboot again to get back to the normal Pop!_OS kernel)
#
# Remove everything again:  sudo bash /home/felix/lfs-provning/ta-bort-kernel.sh
set -euo pipefail
D=/home/felix/lfs-provning
KV=${KV:-7.3.11-ai}
PKG=${PKG:-$D/linux-${KV%-ai}.tar.xz}
ESP=/boot/efi
ROOT_PARTUUID=$(findmnt -no PARTUUID /)

[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -f "$PKG" ] || { echo "$PKG saknas"; exit 1; }
[ -d "$ESP/loader/entries" ] || { echo "hittar inte systemd-boot i $ESP"; exit 1; }
[ -n "$ROOT_PARTUUID" ] || { echo "hittar inte rotpartitionens PARTUUID"; exit 1; }
[ "$(findmnt -no FSTYPE /)" = ext4 ] || { echo "roten är inte ext4"; exit 1; }
for p in "/lib/modules/$KV" "/usr/src/linux-$KV" "$ESP/EFI/lfs-test" "$ESP/loader/entries/lfs-test.conf"; do
    [ -e "$p" ] && { echo "$p finns redan (kör ta-bort-kernel.sh först)"; exit 1; }
done

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
echo "== packar upp kernel och moduler"
tar -xf "$PKG" -C "$tmp" boot "usr/lib/modules/$KV" --exclude="usr/lib/modules/$KV/build"
# The build tree, so that `KVER=$KV lpkg build nvidia-open` finds it.
tar -xf "$PKG" -C / "usr/src/linux-$KV"
# No initramfs is used, so the root file system and NVMe must be built in.
for sym in CONFIG_EXT4_FS=y CONFIG_BLK_DEV_NVME=y; do
    grep -qx "$sym" "$tmp/boot/config-$KV" || { echo "$sym saknas i kerneln, avbryter"; exit 1; }
done
cp -r "$tmp/usr/lib/modules/$KV" "/lib/modules/$KV"
ln -s "../../../src/linux-$KV" "/lib/modules/$KV/build"
depmod "$KV"
echo "   $(find "/lib/modules/$KV" -name '*.ko*' | wc -l) moduler i /lib/modules/$KV"

# The NVIDIA modules (if installera-nvidia.sh adds them) are not loaded by udev
# in this boot: kerneltest.sh loads them at the end, after the Wi-Fi and
# sound results are written, so a hang there cannot lose those results.
echo "== startpost (engångs)"
install -d "$ESP/EFI/lfs-test"
install -m 0644 "$tmp/boot/vmlinuz-$KV" "$ESP/EFI/lfs-test/vmlinuz-$KV"
cat > "$ESP/loader/entries/lfs-test.conf" <<ENTRY
title LFS-provkernel $KV (utan initrd)
linux /EFI/lfs-test/vmlinuz-$KV
options root=PARTUUID=$ROOT_PARTUUID rootfstype=ext4 ro modprobe.blacklist=nvidia,nvidia_modeset,nvidia_drm,nvidia_uvm
ENTRY

echo "== testtjänst som bara körs under $KV"
cat > /etc/systemd/system/lfs-kerneltest.service <<UNIT
[Unit]
Description=LFS test kernel: record Wi-Fi and sound status
ConditionKernelVersion=$KV
After=NetworkManager.service sound.target

[Service]
Type=oneshot
ExecStartPre=/usr/bin/sleep 45
ExecStart=/usr/bin/bash $D/kerneltest.sh

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable lfs-kerneltest.service >/dev/null 2>&1

bootctl set-oneshot lfs-test.conf
echo
echo "Klart. Nästa omstart startar $KV en gång:  sudo reboot"
echo "Testet körs själv cirka en minut efter start och skriver $D/resultat-kernel.txt"
echo "Starta sedan om igen för att komma tillbaka till vanliga Pop!_OS-kerneln."
echo "Blir skärmen svart: håll in strömknappen, nästa start är den vanliga kerneln."
