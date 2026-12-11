#!/usr/bin/bash
# Test the agent's writing tools (MCP server "actions") on this machine
# (Pop!_OS) with the real polkit, systemd and NetworkManager:
#   1. the tests for mcp_actions.py
#   2. the polkit rules asked directly (pkcheck with unit and verb) for user
#      "ai" and for you, including 99-ai-deny.rules, which refuses "ai"
#      everything the others do not handle
#   3. systemctl run as "ai" against two harmless test units: one it may
#      restart and one on the deny list
#   4. NetworkManager's own view of what "ai" may do (nmcli general
#      permissions), and a wifi scan as "ai"
#   5. the MCP tool restart_service run as "ai"
# Nothing real is restarted: only the two test units, which do nothing.
# Everything it installs or creates is removed at the end.
#
#   sudo bash tools/provning/prova-actions.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-actions.txt"
OWNER=${SUDO_USER:-}
RULES=/etc/polkit-1/rules.d/50-ai-actions.rules
DENY=/etc/polkit-1/rules.d/99-ai-deny.rules
OK_UNIT=lfs-prov-dummy.service      # allowed by the rule
NO_UNIT=ai-prov-dummy.service       # matches "ai-*.service": denied

[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -n "$OWNER" ] || { echo "kör med sudo från ditt vanliga konto"; exit 1; }
for f in "$RULES" "$DENY"; do
    [ -e "$f" ] && { echo "$f finns redan, avbryter utan att ändra något"; exit 1; }
done
for u in $OK_UNIT $NO_UNIT; do
    [ -e "/run/systemd/system/$u" ] && { echo "$u finns redan, avbryter"; exit 1; }
done
for c in pkcheck setpriv python3 systemctl nmcli; do
    command -v $c >/dev/null || { echo "$c saknas"; exit 1; }
done

T=$(mktemp -d /tmp/prova-actions.XXXX)
chmod 755 "$T"
created_ai= pids=()
cleanup() {
    echo "== städar"
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
    systemctl stop $OK_UNIT $NO_UNIT 2>/dev/null
    rm -f "/run/systemd/system/$OK_UNIT" "/run/systemd/system/$NO_UNIT" "$RULES" "$DENY"
    systemctl daemon-reload
    [ -n "$created_ai" ] && userdel ai
    rm -rf "$T"
    chown "$OWNER": "$OUT" 2>/dev/null
    echo "klart, resultat i $OUT"
}
trap cleanup EXIT

exec > >(tee "$OUT") 2>&1
echo "# actions-provet, $(date -Is), $(uname -r), $(pkcheck --version), $(systemctl --version | head -1), nmcli $(nmcli --version | awk '{print $NF}')"

echo "== Python-miljö"
python3 -m venv "$T/venv" && "$T/venv/bin/pip" install -q "$REPO/agent[test]" && echo ok

echo "== 1. testerna för mcp_actions (regeltestet hoppas över utan node)"
"$T/venv/bin/python" -m pytest -q -rs -p no:cacheprovider "$REPO/agent/tests/test_mcp_actions.py" 2>&1 | tail -5

echo "== 2. polkit-regeln (0 = ja, 1 = nej, 2 = kräver lösenord)"
install -Dm644 "$REPO/system/polkit/50-ai-actions.rules" "$RULES"
install -Dm644 "$REPO/system/polkit/99-ai-deny.rules" "$DENY"
if ! getent passwd ai >/dev/null; then
    useradd --system --no-create-home --shell /usr/sbin/nologin ai && created_ai=1
    echo "skapade tillfällig användare ai"
fi
sleep 2   # polkitd läser om rules.d när filerna ändras
setpriv --reuid=ai --regid=ai --clear-groups sleep 600 & aipid=$!; pids+=($aipid)
setpriv --reuid="$OWNER" --regid="$(id -g "$OWNER")" --clear-groups sleep 600 & mypid=$!; pids+=($mypid)
sleep 0.5
ask() {  # ask <pid> <action> [unit verb]
    local pid=$1 action=$2 st uid
    st=$(awk '{print $22}' "/proc/$pid/stat"); uid=$(stat -c %u "/proc/$pid")
    if [ $# -ge 4 ]; then
        pkcheck --action-id "$action" --process "$pid,$st,$uid" --detail unit "$3" --detail verb "$4" >/dev/null 2>&1
    else
        pkcheck --action-id "$action" --process "$pid,$st,$uid" >/dev/null 2>&1
    fi
    echo $?
}
M=org.freedesktop.systemd1.manage-units
for u in NetworkManager.service bluetooth.service cups.service systemd-resolved.service; do
    echo "ai startar om $u (ska vara 0): $(ask $aipid $M $u restart)"
done
for u in dbus.service polkit.service systemd-logind.service gdm.service display-manager.service ai-goose.service getty@tty1.service user@1000.service; do
    echo "ai startar om $u (ska vara 1): $(ask $aipid $M $u restart)"
done
for v in stop start reload; do
    echo "ai $v cups.service (ska vara 1): $(ask $aipid $M cups.service $v)"
done
echo "ai manage-unit-files (ska vara 1): $(ask $aipid org.freedesktop.systemd1.manage-unit-files)"
echo "$OWNER startar om cups.service (ska vara 2, eller 0 om du redan har angett lösenord): $(ask $mypid $M cups.service restart)"
for a in network-control wifi.scan; do
    echo "ai NetworkManager $a (ska vara 0): $(ask $aipid org.freedesktop.NetworkManager.$a)"
done
for a in enable-disable-network enable-disable-wifi settings.modify.system settings.modify.own; do
    echo "ai NetworkManager $a (ska vara 1): $(ask $aipid org.freedesktop.NetworkManager.$a)"
done
for a in org.freedesktop.udisks2.filesystem-mount org.freedesktop.login1.power-off org.freedesktop.timedate1.set-time; do
    echo "ai $a (ska vara 1, 99-ai-deny): $(ask $aipid $a)"
    echo "$OWNER $a (ska inte vara 1): $(ask $mypid $a)"
done
echo "ai org.freedesktop.Flatpak.metadata-update (ska inte vara 1, undantaget): $(ask $aipid org.freedesktop.Flatpak.metadata-update)"

echo "== 3. systemctl som ai mot två provenheter som inte gör något"
for u in $OK_UNIT $NO_UNIT; do
    printf '[Unit]\nDescription=Provenhet för prova-actions.sh\n[Service]\nType=oneshot\nRemainAfterExit=yes\nExecStart=/bin/true\n' \
        > "/run/systemd/system/$u"
done
systemctl daemon-reload
systemctl start $OK_UNIT $NO_UNIT
as_ai() { setpriv --reuid=ai --regid=ai --clear-groups "$@"; }
as_ai systemctl restart --no-ask-password $OK_UNIT; echo "ai: restart $OK_UNIT, exitkod $? (ska vara 0)"
as_ai systemctl stop --no-ask-password $OK_UNIT 2>&1; echo "ai: stop $OK_UNIT, exitkod $? (ska inte vara 0)"
as_ai systemctl restart --no-ask-password $NO_UNIT 2>&1; echo "ai: restart $NO_UNIT, exitkod $? (ska inte vara 0)"
echo "systemd loggar vem som startade om:"
journalctl -q --since "-2min" -u $OK_UNIT --no-pager | tail -4

echo "== 4. NetworkManager som ai"
as_ai nmcli general permissions | grep -E 'network-control|wifi.scan|enable-disable-network|settings.modify.system'
as_ai nmcli device wifi rescan 2>&1; echo "ai: wifi rescan, exitkod $? (0, eller fel om en skanning nyss gjordes)"

echo "== 5. MCP-verktyget restart_service som ai"
# A copy that "ai" can read: the repo usually lies under a home directory
# that is closed to other users.
install -m644 "$REPO/system/polkit/50-ai-actions.rules" "$T/50-ai-actions.rules"
as_ai env AI_ACTIONS_RULES="$T/50-ai-actions.rules" HOME="$T" \
    "$T/venv/bin/python" - "$OK_UNIT" "$NO_UNIT" <<'EOF'
import sys
from mcp.server.mcpserver.exceptions import ToolError
from ai_agent import mcp_actions as ma
ok, no = sys.argv[1], sys.argv[2]
print("restart_service", ok, "->", ma.restart_service(ok, "prova-actions.sh"))
for unit in (no, "dbus.service"):
    try:
        ma.restart_service(unit, "prova-actions.sh")
        print("restart_service", unit, "-> TILLÄTS (fel!)")
    except ToolError as e:
        print("restart_service", unit, "-> nekad:", e)
EOF
