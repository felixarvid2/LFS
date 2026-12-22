#!/usr/bin/bash
# Add the lpkg-built NVIDIA modules and GSP firmware to the test kernel that
# installera-kernel.sh installed. Removed again by ta-bort-kernel.sh.
#
#   sudo bash installera-nvidia.sh <nvidia-open-paket> <nvidia-utils-paket>
set -euo pipefail
KV=${KV:-7.3.10-ai}
OPEN=$1 UTILS=$2
[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -d "/lib/modules/$KV" ] || { echo "kör installera-kernel.sh först"; exit 1; }
ver=$(basename "$OPEN" | sed 's/^nvidia-open-\(.*\)\.tar\.xz$/\1/')
fw=/lib/firmware/nvidia/$ver
[ -e "$fw" ] && { echo "$fw finns redan, rör den inte"; exit 1; }

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
tar -xf "$OPEN" -C "$tmp" "usr/lib/modules/$KV/extra/nvidia"
install -d "/lib/modules/$KV/extra/nvidia"
install -m644 "$tmp/usr/lib/modules/$KV/extra/nvidia/"*.ko "/lib/modules/$KV/extra/nvidia/"
depmod "$KV"
tar -xf "$UTILS" -C "$tmp" "usr/lib/firmware/nvidia/$ver"
install -d "$fw"
install -m644 "$tmp/usr/lib/firmware/nvidia/$ver/"* "$fw/"
echo "$fw" > /lib/firmware/nvidia/.lfs-provning
echo "moduler: $(ls "/lib/modules/$KV/extra/nvidia" | tr '\n' ' ')"
echo "firmware: $(ls "$fw" | tr '\n' ' ')"
modinfo -k "$KV" nvidia | grep -E '^(version|vermagic)'
