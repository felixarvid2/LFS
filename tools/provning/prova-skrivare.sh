#!/usr/bin/bash
# Printer status as the agent sees it (agent/src/ai_agent/printers.py), A16 in
# docs/att-prova.md. Run as your own user; it asks for sudo to add a queue
# called ai-prova that points at an address where no printer answers, stops
# it, and removes it again. Your real printers are only read.
#
#   bash tools/provning/prova-skrivare.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-skrivare.txt"
VENV="${AIVENV:-/tmp/aivenv}"
SUDO="${SUDO-sudo}"
Q=ai-prova
command -v lpstat >/dev/null || { echo "CUPS saknas: sudo apt install cups"; exit 1; }

cleanup() { $SUDO lpadmin -x "$Q" 2>/dev/null; }
trap cleanup EXIT
exec > >(tee "$OUT") 2>&1

echo "== enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_printers.py 2>&1 | tail -2)

status() {
    (cd "$REPO/agent" && "$VENV/bin/python" -c '
from ai_agent import health, printers
s = printers.status()
for p in s.get("printers", []):
    print("  {name}: {state}, jobb {jobs}, tar emot {accepting}, orsaker {reasons}, "
          "standard {default}".format(**p))
print("  CUPS igång:", s.get("running"))
for f in health.printers(lambda: s):
    print("  fynd:", f["id"], f["severity"], "-", f["title"])
')
}

echo "== dina skrivare, som agenten ser dem"
status

echo "== en tillfällig kö som stoppas"
$SUDO lpadmin -p "$Q" -E -v ipp://127.0.0.1:9/ipp/print -m raw 2>/dev/null \
    || $SUDO lpadmin -p "$Q" -E -v ipp://127.0.0.1:9/ipp/print
$SUDO cupsdisable -r "provning" "$Q"
S="$(status)"
echo "$S" | grep -E "$Q|CUPS" || echo "FEL: kön $Q syns inte"
echo "$S" | grep -q "printer:stopped:$Q info" && echo "OK: den stoppade kön är ett info-fynd" \
    || echo "FEL: inget fynd för den stoppade kön"
cleanup
status | grep -q "$Q" && echo "FEL: kön finns kvar" || echo "OK: kön är borttagen"
echo "Resultatet finns i $OUT"
