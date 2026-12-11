#!/usr/bin/bash
# Battery charge limit as the agent sees it (agent/src/ai_agent/battery.py),
# A17 in docs/att-prova.md. Run as your own user. It reads the charge mode,
# asks for sudo to switch on Lenovo's conservation mode (charging stops at
# about 80 %) with a temporary config file, reads it back, and puts the mode
# back as it was. /etc/battery-charge.conf is not touched.
#
#   bash tools/provning/prova-batteri.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-batteri.txt"
VENV="${AIVENV:-/tmp/aivenv}"
SUDO="${SUDO-sudo}"
CONF="$(mktemp --suffix=.conf)"
trap 'rm -f -- "$CONF"' EXIT
exec > >(tee "$OUT") 2>&1

py() { (cd "$REPO/agent" && "$VENV/bin/python" "$@"); }

echo "== enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_battery.py 2>&1 | tail -2)

echo "== kärnan"
uname -r
for f in /sys/class/power_supply/BAT*/charge_types /sys/class/power_supply/BAT*/charge_control_end_threshold \
         /sys/bus/platform/drivers/ideapad_acpi/*/conservation_mode; do
    [ -e "$f" ] && echo "  $f: $(cat "$f")"
done

mode() { py -c 'from ai_agent import battery; b = battery.batteries(); print(b[0]["mode"] if b and b[0]["mode"] else "")'; }

echo "== som agenten ser det"
py -c '
from ai_agent import battery
for b in battery.batteries():
    print("  {name}: läge {mode}, lägen {modes}, via {mode_via}, gräns {limit_percent}".format(**b))'

before="$(mode)"
if [ -z "$before" ]; then
    echo "INTE OK: batteriet har inget laddläge som agenten kan läsa (charge_types eller conservation_mode)"
    exit 1
fi

apply() {
    echo "mode = $1" > "$CONF"
    (cd "$REPO/agent" && $SUDO env AI_BATTERY_CONF="$CONF" "$VENV/bin/python" -m ai_agent.battery apply)
}

echo "== slå på long-life (var: $before)"
apply long-life
after="$(mode)"
[ "$after" = long-life ] && echo "OK: läget är long-life" || echo "INTE OK: läget är $after"

case "$before" in
standard|long-life|fast)
    echo "== tillbaka till $before"
    apply "$before"
    back="$(mode)"
    [ "$back" = "$before" ] && echo "OK: läget är $before igen" || echo "INTE OK: läget är $back"
    ;;
*)
    echo "OBS: läget var $before, som ai-battery-charge inte kan ställa in. Ställ tillbaka det själv,"
    echo "     till exempel: echo ... | sudo tee /sys/class/power_supply/BAT0/charge_types"
    ;;
esac
