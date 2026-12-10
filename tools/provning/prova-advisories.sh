#!/usr/bin/bash
# Security advisories (ai-advisories) under Pop!_OS, A11 in docs/att-prova.md.
# Run as your own user, with the venv from "Förberedelse" (/tmp/aivenv):
#   1. the unit tests
#   2. the real advisories from linuxfromscratch.org, into a temporary directory
#   3. matched against a temporary lpkg database with every LFS 13.1 package,
#      as adopt-lfs.sh registers them on the LFS system
#   4. the health check's findings from them
# Nothing is installed or saved outside the temporary directory, and the
# results file only names LFS packages and advisories.
#
#   bash tools/provning/prova-advisories.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-advisories.txt"
VENV="${AIVENV:-/tmp/aivenv}"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

[ -x "$VENV/bin/ai-advisories" ] || {
    echo "$VENV saknar ai-advisories: kör pip-raden i Förberedelse (docs/att-prova.md) igen"
    exit 1; }

exec > >(tee "$OUT") 2>&1
echo "== prova-advisories $(date -Is)"

echo "== 1. enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_advisories.py 2>&1 | tail -2)

export AI_ADVISORIES="$T/state/advisories.json" LPKG_DB="$T/db.sqlite" AI_LFS_RELEASE=13.1
export AI_HEALTH_REPORT="$T/report.json" AI_AGENT_CONFIG="$T/none.toml"

echo "== 2. hämta från linuxfromscratch.org"
time "$VENV/bin/ai-advisories" fetch || { echo "FEL: hämtningen misslyckades"; exit 1; }
python3 - "$AI_ADVISORIES" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["advisories"]
none = [x["id"] for x in a if not x["fixed"]]
print(f"{len(a)} meddelanden, {len(none)} utan version: {' '.join(none)}")
PY

echo "== 3. mot alla LFS 13.1-paket"
grep -v '^#' "$REPO/lpkg/lfs-13.1-packages.txt" | while read -r name version; do
    [ -n "$name" ] && python3 "$REPO/lpkg/lpkg.py" --root "$T/root" --db "$LPKG_DB" \
        adopt "$name" "$version" --description "LFS 13.1" >/dev/null
done
"$VENV/bin/ai-advisories"

echo "== 4. hälsokollens fynd"
"$VENV/bin/ai-health" check --json | python3 -c '
import json, sys
for f in json.load(sys.stdin)["findings"]:
    if f["id"].startswith("advisor"): print(f["severity"], "|", f["title"])'
