#!/usr/bin/bash
# Disk health (SMART) as the agent sees it (agent/src/ai_agent/disks.py), A18
# in docs/att-prova.md. Run as your own user; it asks for sudo, because SMART
# needs root. It reads the disks twice: once as plain root, and once inside
# the sandbox of system/systemd/ai-disk-health.service (systemd-run with the
# unit's own settings), to show that the sandbox lets smartctl through.
# Nothing is written to the disks or installed.
#
#   bash tools/provning/prova-disk.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-disk.txt"
VENV="${AIVENV:-/tmp/aivenv}"
SUDO="${SUDO-sudo}"
UNIT="$REPO/system/systemd/ai-disk-health.service"
command -v smartctl >/dev/null || [ -x /usr/sbin/smartctl ] \
    || { echo "smartctl saknas: sudo apt install smartmontools"; exit 1; }
exec > >(tee "$OUT") 2>&1

echo "== enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_disks.py 2>&1 | tail -2)

echo "== diskarna"
(cd "$REPO/agent" && "$VENV/bin/python" -c 'from ai_agent import disks; print(" ".join(disks.devices()))')
smartctl --version | head -1

echo "== som root"
(cd "$REPO/agent" && $SUDO "$VENV/bin/python" -m ai_agent.disks) \
    && echo "OK: smartctl läste diskarna som root" || echo "INTE OK som root"

echo "== i tjänstens sandlåda"
# The unit's [Service] settings, except how it runs and where it saves. The
# venv lives in /tmp and the repository in /home here, so those two settings
# are loosened for the test (the installed service runs from /opt/ai).
props=()
while IFS= read -r line; do
    case "$line" in
        ''|'#'*|'['*|ExecStart=*|Environment=*|CacheDirectory*|StandardOutput=*|Type=*) ;;
        *) props+=(-p "$line") ;;
    esac
done < <(sed -n '/^\[Service\]/,$p' "$UNIT")
props+=(-p ProtectHome=read-only -p PrivateTmp=no)
if $SUDO systemd-run --quiet --wait --pipe --collect "${props[@]}" \
        -p WorkingDirectory="$REPO/agent" "$VENV/bin/python" -m ai_agent.disks; then
    echo "OK: smartctl läste diskarna i sandlådan"
else
    echo "INTE OK i sandlådan (jämför med raden som root ovan)"
fi

echo "== hälsokollen med den här rapporten"
# A directory: root replaces the report file inside it, and in the sticky
# /tmp the user could then not remove a root-owned file.
TMPD="$(mktemp -d)"
TMPR="$TMPD/report.json"
trap '$SUDO rm -rf -- "$TMPD"' EXIT
(cd "$REPO/agent" && $SUDO env AI_DISK_HEALTH="$TMPR" "$VENV/bin/python" -m ai_agent.disks --save >/dev/null)
(cd "$REPO/agent" && "$VENV/bin/python" -c '
import sys
from pathlib import Path
from ai_agent import health
found = health.disk_health(Path(sys.argv[1]))
print("  inga fynd: diskarna mår bra" if not found else "\n".join(
    "  {severity}: {title}: {detail}".format(**f) for f in found))' "$TMPR")
