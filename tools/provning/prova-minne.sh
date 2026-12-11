#!/usr/bin/bash
# Memory defaults (recipes/desktop-defaults, docs/minne.md), A19 in
# docs/att-prova.md. Run as your own user in the graphical session; no sudo.
#
# It looks at what Pop!_OS has (PSI, systemd-oomd, zram, swap), checks that
# COSMIC starts programs as units of their own in app.slice, and then lets
# systemd-oomd kill a memory hog for real: a slice of its own with a small
# MemoryHigh and no swap, the same ManagedOOMMemoryPressure=kill as the
# recipe, and a Python process that keeps allocating. The rest of the
# system is not touched. Finally the agent's health check must find the kill
# in the journal.
#
#   bash tools/provning/prova-minne.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-minne.txt"
VENV="${AIVENV:-/tmp/aivenv}"
SLICE=ai-prova-oom.slice
HOG=ai-prova-oom-hog
UNITDIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

cleanup() {
    systemctl --user stop "$HOG.service" 2>/dev/null
    systemctl --user reset-failed "$HOG.service" 2>/dev/null
    rm -f -- "$UNITDIR/$SLICE"
    systemctl --user daemon-reload
}
trap cleanup EXIT
exec > >(tee "$OUT") 2>&1

echo "== enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_health.py -k "oom or program_name" 2>&1 | tail -2)

echo "== kärnan och systemd"
uname -r
[ -r /proc/pressure/memory ] && echo "  PSI: $(head -1 /proc/pressure/memory)" || echo "  PSI saknas"
systemctl --version | head -1
echo "  systemd-oomd: $(systemctl is-active systemd-oomd.service)"
command -v oomctl >/dev/null && echo "  oomctl finns" || echo "  oomctl saknas"
echo "  swap:"
swapon --show 2>/dev/null | sed 's/^/    /'
zramctl 2>/dev/null | sed 's/^/    /'
echo "  vm.swappiness=$(sysctl -n vm.swappiness) vm.max_map_count=$(sysctl -n vm.max_map_count)"

echo "== program som COSMIC har startat"
units=$(systemctl --user list-units --type=service --state=running --no-legend 'app-*' | awk '{print $1}')
if [ -z "$units" ]; then
    echo "  inga app-*.service: starta ett program från dockan eller app-biblioteket och kör igen"
else
    for u in $units; do
        echo "  $u i $(systemctl --user show -p Slice --value "$u")"
    done
fi

if [ "$(systemctl is-active systemd-oomd.service)" != active ]; then
    echo "INTE PROVAT: systemd-oomd körs inte (Pop!_OS: sudo apt install systemd-oomd)"
    exit 1
fi

echo "== låt systemd-oomd döda ett provprogram"
mkdir -p "$UNITDIR"
cat > "$UNITDIR/$SLICE" <<'EOF'
[Slice]
MemoryHigh=200M
MemorySwapMax=0
ManagedOOMMemoryPressure=kill
ManagedOOMMemoryPressureLimit=20%
EOF
systemctl --user daemon-reload
start=$(date +%s)
systemctl --user reset-failed "$HOG.service" 2>/dev/null
systemd-run --user --quiet --unit="$HOG" --slice="$SLICE" -p RuntimeMaxSec=150 \
    python3 -c '
import time
hog = []
while True:
    hog.append(bytearray(32 * 2**20))
    time.sleep(0.05)'
for _ in $(seq 1 150); do
    systemctl --user is-active --quiet "$HOG.service" || break
    sleep 1
done
result=$(systemctl --user show -p Result --value "$HOG.service")
echo "  efter $(( $(date +%s) - start )) s: Result=$result"
[ "$result" = oom-kill ] && echo "OK: systemd-oomd dödade provprogrammet" \
    || echo "INTE OK: provprogrammet dödades inte av systemd-oomd (Result=$result)"
journalctl --user -q --no-pager -o cat --since="@$start" MESSAGE_ID=d989611b15e44c9dbf31e3c81256e4ed | sed 's/^/  /'

echo "== hälsokollen"
(cd "$REPO/agent" && "$VENV/bin/python" -c '
from ai_agent import health
found = [f for f in health.oom_kills(since="-10min") if f["id"] == "memory:oom:ai-prova-oom-hog"]
print("OK: hälsokollen hittar dödandet: " + found[0]["detail"] if found
      else "INTE OK: hälsokollen hittar inte dödandet (kan du läsa journalen? groups | grep -e adm -e systemd-journal)")')
