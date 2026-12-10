#!/usr/bin/bash
# The restart check (ai-restarts) under Pop!_OS, A12 in docs/att-prova.md.
# Run as your own user, with the venv from "Förberedelse" (/tmp/aivenv):
#   1. the unit tests
#   2. a program that has a library loaded, which is then replaced: found?
#   3. the real system as you (only your processes), and with sudo (all),
#      e.g. after an apt upgrade
#   4. the same with the sandbox of ai-restarts.service (systemd-run): the
#      sandbox must not hide any process
# Nothing is installed. The results file names services, programs and the
# replaced files under /usr: read it before you push it.
#
#   bash tools/provning/prova-restarts.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-restarts.txt"
VENV="${AIVENV:-/tmp/aivenv}"
T="$(mktemp -d)"
trap 'kill "${DEMO:-0}" 2>/dev/null; rm -rf "$T"' EXIT

[ -x "$VENV/bin/ai-restarts" ] || {
    echo "$VENV saknar ai-restarts: kör pip-raden i Förberedelse (docs/att-prova.md) igen"
    exit 1; }

exec > >(tee "$OUT") 2>&1
echo "== prova-restarts $(date -Is)"

echo "== 1. enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_restarts.py 2>&1 | tail -2)

echo "== 2. ett program med ett utbytt bibliotek"
LIB="$(python3 -c 'import ctypes.util; print(ctypes.util.find_library("z"))')"
mkdir -p "$T/usr/lib"
cp "$(/sbin/ldconfig -p | awk -v l="$LIB" '$1 == l {print $NF; exit}')" "$T/usr/lib/libdemo.so"
python3 -c "import ctypes, time; ctypes.CDLL('$T/usr/lib/libdemo.so'); time.sleep(60)" &
DEMO=$!
sleep 1
cp "$T/usr/lib/libdemo.so" "$T/usr/lib/.new" && mv "$T/usr/lib/.new" "$T/usr/lib/libdemo.so"
"$VENV/bin/python" - "$T/" "$DEMO" <<'PY'
import sys
from ai_agent import restarts as r
r.WATCHED = r.WATCHED + (sys.argv[1],)
found = [e for e in r.advise(r.scan(), lambda u: False) if int(sys.argv[2]) in e["pids"]]
print(f"OK: hittad i {found[0]['unit'] or '?'} ({found[0]['action']})" if found
      else "FEL: programmet med det utbytta biblioteket hittades inte")
PY
kill "$DEMO" 2>/dev/null

echo "== 3. det riktiga systemet"
echo "-- som du:"
"$VENV/bin/ai-restarts"
echo "-- med sudo (alla processer):"
sudo "$VENV/bin/ai-restarts" --json > "$T/all.json" && sudo "$VENV/bin/ai-restarts"

echo "== 4. i sandlådan från ai-restarts.service"
props=()
while IFS= read -r line; do
    case "$line" in ''|'#'*|'['*|ExecStart=*|Environment=*|RuntimeDirectory*|Description=*|Documentation=*|Before=*|Type=*) ;;
        *) props+=(-p "$line") ;;
    esac
done < "$REPO/system/systemd/ai-restarts.service"
# The venv is in /tmp, which the unit's PrivateTmp would hide.
sudo systemd-run --quiet --wait --pipe --collect "${props[@]}" -p PrivateTmp=no \
    "$VENV/bin/ai-restarts" --json > "$T/sandbox.json" \
    || { echo "FEL: ai-restarts misslyckades i sandlådan"; exit 1; }
python3 - "$T/all.json" "$T/sandbox.json" <<'PY'
import json, sys
a, b = (json.load(open(p)) for p in sys.argv[1:])
ua, ub = ({e["unit"] for e in d["units"]} for d in (a, b))
print(f"utan sandlåda {len(ua)} enheter, i sandlådan {len(ub)}; complete={b['complete']}")
print("OK: samma enheter" if ua == ub else f"SKILLNAD: bara utan sandlåda {sorted(ua - ub)}, "
      f"bara i sandlådan {sorted(ub - ua)} (kan vara en process som hann sluta)")
PY
echo "== klart: $OUT"
