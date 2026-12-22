#!/usr/bin/bash
# Remove everything installera-kernel.sh added.
#   sudo bash /home/felix/lfs-provning/ta-bort-kernel.sh
#   sudo KV=7.3.8-ai bash …/ta-bort-kernel.sh      an older test kernel
set -uo pipefail
KV=${KV:-7.3.10-ai}
[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ "$(uname -r)" = "$KV" ] && { echo "du kör $KV just nu, starta om till Pop!_OS-kerneln först"; exit 1; }
systemctl disable lfs-kerneltest.service >/dev/null 2>&1
rm -f /etc/systemd/system/lfs-kerneltest.service
systemctl daemon-reload
rm -rf "/lib/modules/$KV" "/usr/src/linux-$KV" /boot/efi/EFI/lfs-test
[ -f /lib/firmware/nvidia/.lfs-provning ] && rm -rf "$(cat /lib/firmware/nvidia/.lfs-provning)" /lib/firmware/nvidia/.lfs-provning
rm -f /boot/efi/loader/entries/lfs-test.conf
bootctl set-oneshot "" >/dev/null 2>&1
echo "borttaget"
