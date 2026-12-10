#!/usr/bin/bash
# The health check (ai-health) under Pop!_OS COSMIC, A9 in docs/att-prova.md.
# Run as your own user in the desktop session, with the venv from
# "Förberedelse" (/tmp/aivenv):
#   1. the unit tests
#   2. the real checks on this laptop (failed units, disk, kernel, battery,
#      coredumps): nothing is saved, nothing is changed
#   3. a notification from a sample report in a temporary directory: click
#      "Ask the agent" (opens a terminal with ai) or "Dismiss"
#   4. the same report again: no new notification
# Step 3 needs you in the group ai-users (A5). The results file names
# failed services on this laptop: read it before you push it.
#
#   bash tools/provning/prova-health.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-health.txt"
VENV="${AIVENV:-/tmp/aivenv}"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT

[ "$(id -u)" -ne 0 ] || { echo "kör som ditt vanliga konto, i skrivbordet"; exit 1; }
[ -x "$VENV/bin/ai-health" ] || { echo "$VENV saknar ai-health: se Förberedelse i docs/att-prova.md"; exit 1; }

exec > >(tee "$OUT") 2>&1
echo "== prova-health $(date -Is) på $(uname -r)"

echo "== 1. enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_health.py 2>&1 | tail -2)

echo "== 2. de riktiga kontrollerna här"
"$VENV/bin/ai-health" check
echo "-- som JSON (bara id och grad)"
"$VENV/bin/ai-health" check --json | python3 -c '
import json, sys
r = json.load(sys.stdin)
for f in r["findings"]: print(f["severity"], f["id"])
for e in r["errors"]: print("FEL", e["check"], e["error"])'
echo "-- coredumpctl: $(command -v coredumpctl || echo saknas)"

echo "== 3. en notis från en exempelrapport"
if ! id -nG | tr ' ' '\n' | grep -qx ai-users; then
    echo "HOPPAR ÖVER: du är inte med i ai-users (A5: sudo usermod -aG ai-users $USER, logga ut och in)"
    exit 0
fi
python3 - "$T/report.json" <<'PY'
import datetime, json, sys
now = datetime.datetime.now(datetime.timezone.utc).isoformat()
json.dump({"checked": now, "errors": [], "findings": [
    {"id": "prov:1", "severity": "problem", "title": "prova-health: a sample problem",
     "detail": "Not real. Click Ask the agent or Dismiss.",
     "ask": "This is a test of the health check's notification. Just answer: received."},
    {"id": "prov:2", "severity": "info", "title": "an info finding, never notified"}]},
    open(sys.argv[1], "w"))
PY
echo "En notis ska visas nu. Klicka på en knapp (väntar högst 2 minuter)."
AI_HEALTH_REPORT="$T/report.json" XDG_STATE_HOME="$T/state" \
    timeout 150 "$VENV/bin/ai-health" notify; echo "rc=$?"

echo "== 4. samma rapport igen: ingen ny notis"
AI_HEALTH_REPORT="$T/report.json" XDG_STATE_HOME="$T/state" \
    timeout 30 "$VENV/bin/ai-health" notify; echo "rc=$?"
