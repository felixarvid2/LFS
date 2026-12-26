#!/usr/bin/env bash
# Sätter ihop ISO-filen av delarna (ai-native-lfs.iso.zst.01 …) i samma mapp.
#   bash ihop.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
iso=ai-native-lfs.iso
[ -f SHA256SUMS ] || { echo "SHA256SUMS ska ligga i samma mapp" >&2; exit 1; }
echo "Kontrollerar delarna"
grep -F "$iso.zst." SHA256SUMS | sha256sum -c --quiet
command -v zstd >/dev/null || { echo "zstd saknas: sudo apt install zstd" >&2; exit 1; }
[ ! -e "$iso" ] || { echo "$iso finns redan" >&2; exit 1; }
echo "Sätter ihop $iso (6,2 GB)"
cat "$iso".zst.?? | zstd -dc > "$iso.del"
summa=$(sha256sum < "$iso.del"); summa=${summa%% *}
if ! grep -qx "$summa  $iso" SHA256SUMS; then
    echo "$iso.del har fel summa: hämta delarna igen" >&2; exit 1
fi
mv "$iso.del" "$iso"
echo "Klar. Skriv den till ett USB-minne på minst 32 GB (allt på minnet raderas):"
echo "  sudo dd if=$iso of=/dev/sdX bs=4M conv=fsync status=progress"
