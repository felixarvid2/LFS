#!/usr/bin/bash
# Register the packages built by hand from the LFS book with lpkg, so that
# recipes can depend on them (e.g. "python", "openssl", "kmod").
# Run once, as root, after LFS chapter 8:   ./lpkg/adopt-lfs.sh
# Packages lpkg already knows are skipped: one that a security update has
# since installed from a recipe must keep its new version and file list.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
lpkg="${LPKG:-python3 $here/lpkg.py}"
while read -r name version; do
    case "$name" in ''|'#'*) continue ;; esac
    if $lpkg info "$name" >/dev/null 2>&1; then
        echo "lpkg: $name is already registered, skipped"
        continue
    fi
    $lpkg adopt "$name" "$version" --description "LFS 13.1"
done < "$here/lfs-13.1-packages.txt"
