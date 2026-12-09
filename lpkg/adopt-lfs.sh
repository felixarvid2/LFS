#!/usr/bin/bash
# Register the packages built by hand from the LFS book with lpkg, so that
# recipes can depend on them (e.g. "python", "openssl", "kmod").
# Run once, as root, after LFS chapter 8:   ./lpkg/adopt-lfs.sh
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
lpkg="${LPKG:-python3 $here/lpkg.py}"
while read -r name version; do
    case "$name" in ''|'#'*) continue ;; esac
    $lpkg adopt "$name" "$version" --description "LFS 13.1"
done < "$here/lfs-13.1-packages.txt"
