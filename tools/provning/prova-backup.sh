#!/usr/bin/bash
# Home snapshots and backups (ai-backup) under Pop!_OS, A13 in docs/att-prova.md.
# Run as your own user, with the venv from "Förberedelse" (/tmp/aivenv). The
# btrfs tests need root (sudo): they make two small btrfs file systems on loop
# devices in a temporary directory, one laid out as the laptop's, one as the
# backup disk, and send snapshots from one to the other with Pop!_OS's kernel
# and btrfs-progs. Nothing on your own disks is touched.
#
#   sudo apt install btrfs-progs
#   bash tools/provning/prova-backup.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-backup.txt"
VENV="${AIVENV:-/tmp/aivenv}"

[ -x "$VENV/bin/ai-backup" ] || {
    echo "$VENV saknar ai-backup: kör pip-raden i Förberedelse (docs/att-prova.md) igen"
    exit 1; }
command -v mkfs.btrfs >/dev/null || { echo "installera btrfs-progs först"; exit 1; }

exec > >(tee "$OUT") 2>&1
echo "== prova-backup $(date -Is)"
echo "kernel $(uname -r), $(btrfs --version)"

echo "== 1. tester som vanlig användare (btrfs-testerna hoppas över)"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_backup.py 2>&1 | tail -2)

echo "== 2. btrfs-testerna som root, på loop-enheter"
# No root-owned __pycache__ or .pytest_cache in your checkout.
(cd "$REPO/agent" && sudo env PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" -m pytest -q -rs -p no:cacheprovider \
    tests/test_backup.py tests/test_snapshot.py 2>&1 | tail -5)
losetup -a | grep -c 'pytest' | sed 's/^/loop-enheter kvar efter testerna (ska vara 0): /'

echo "== 3. status utan installation"
AI_BACKUP_STATE="$(mktemp -d)/state.json" "$VENV/bin/ai-backup"
echo "== klart: $OUT"
