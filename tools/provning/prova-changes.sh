#!/usr/bin/bash
# Test the agent's tools that change files (MCP server "changes", root helper
# ai-changesd) on this machine (Pop!_OS) with the real polkit:
#   1. the tests for changes.py, changesd.py and mcp_changes.py
#   2. the polkit rule asked directly (pkcheck with path or package) for user
#      "ai" and for you
#   3. the helper run as root on a test socket, against a copy of /etc in a
#      temporary directory, asked by a process running as "ai":
#      edit, create, a protected file, undo, and the same request from you
#   4. the same without a btrfs snapshot layout: refused, unless
#      require_snapshot = false
# Nothing in the real /etc is changed. The polkit action and rule are
# installed for the test and removed at the end (unless they were there).
#
#   sudo bash tools/provning/prova-changes.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-changes.txt"
OWNER=${SUDO_USER:-}
RULES=/etc/polkit-1/rules.d/50-ai-changes.rules
POLICY=/usr/share/polkit-1/actions/lfs.ainative.changes.policy

[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -n "$OWNER" ] || { echo "kör med sudo från ditt vanliga konto"; exit 1; }
for c in pkcheck setpriv python3; do
    command -v $c >/dev/null || { echo "$c saknas"; exit 1; }
done

T=$(mktemp -d /tmp/prova-changes.XXXX)
chmod 755 "$T"
created_ai= installed= pids=()
cleanup() {
    echo "== städar"
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
    [ -n "$installed" ] && rm -f "$RULES" "$POLICY"
    [ -n "$created_ai" ] && userdel ai
    rm -rf "$T"
    chown "$OWNER": "$OUT" 2>/dev/null
    echo "klart, resultat i $OUT"
}
trap cleanup EXIT

exec > >(tee "$OUT") 2>&1
echo "# changes-provet, $(date -Is), $(uname -r), $(pkcheck --version)"

echo "== Python-miljö"
python3 -m venv "$T/venv" && "$T/venv/bin/pip" install -q "$REPO/agent[test]" && echo ok

echo "== 1. testerna (regeltestet hoppas över utan node, btrfs-testet utan btrfs-progs)"
"$T/venv/bin/python" -m pytest -q -rs -p no:cacheprovider "$REPO/agent/tests/test_changes.py" 2>&1 | tail -6

echo "== 2. polkit-regeln (0 = ja, 1 = nej, 2 = kräver lösenord)"
if [ -e "$RULES" ] || [ -e "$POLICY" ]; then
    echo "regeln eller åtgärden finns redan (install-agent.sh?): de används och lämnas kvar"
    cmp -s "$RULES" "$REPO/system/polkit/50-ai-changes.rules" || echo "OBS: $RULES skiljer sig från repot"
else
    install -Dm644 "$REPO/system/polkit/lfs.ainative.changes.policy" "$POLICY"
    install -Dm644 "$REPO/system/polkit/50-ai-changes.rules" "$RULES"
    installed=1
fi
if ! getent passwd ai >/dev/null; then
    useradd --system --no-create-home --shell /usr/sbin/nologin ai && created_ai=1
    echo "skapade tillfällig användare ai"
fi
sleep 2   # polkitd läser om rules.d och actions när filerna ändras
setpriv --reuid=ai --regid=ai --clear-groups sleep 600 & aipid=$!; pids+=($aipid)
setpriv --reuid="$OWNER" --regid="$(id -g "$OWNER")" --clear-groups sleep 600 & mypid=$!; pids+=($mypid)
sleep 0.5
ask() {  # ask <pid> <action> <key> <value>
    local st uid
    st=$(awk '{print $22}' "/proc/$1/stat"); uid=$(stat -c %u "/proc/$1")
    pkcheck --action-id "$2" --process "$1,$st,$uid" --detail "$3" "$4" >/dev/null 2>&1
    echo $?
}
E=lfs.ainative.changes.edit-file
I=lfs.ainative.changes.install-package
for p in /etc/systemd/logind.conf.d/50-ai.conf /etc/NetworkManager/conf.d/50-ai.conf /etc/bluetooth/main.conf; do
    echo "ai ändrar $p (ska vara 0): $(ask $aipid $E path $p)"
done
for p in /etc/systemd/logind.conf /etc/sudoers /etc/ai/agent.toml /etc/pam.d/sudo /etc/systemd/system/x.service \
         /etc/udev/rules.d/99-x.rules /etc/../etc/sudoers /etc/hosts; do
    echo "ai ändrar $p (ska vara 1): $(ask $aipid $E path $p)"
done
echo "ai installerar kladd (ska vara 0): $(ask $aipid $I package kladd)"
for p in linux nvidia-open goose; do
    echo "ai installerar $p (ska vara 1): $(ask $aipid $I package $p)"
done
echo "$OWNER ändrar /etc/bluetooth/main.conf (ska vara 2, eller 0 om du nyss angav lösenord): $(ask $mypid $E path /etc/bluetooth/main.conf)"

echo "== 3. hjälparen som root mot en kopia av /etc, frågad av ai"
mkdir -p "$T/root/etc/bluetooth" "$T/store" "$T/out"
chmod 777 "$T/out"   # the client, running as ai or you, leaves the change id here
printf '[General]\n#AutoEnable=true\nName=prov\n' > "$T/root/etc/bluetooth/main.conf"
printf '[changes]\nrequire_snapshot = false\n' > "$T/agent.toml"
cat > "$T/client.py" <<'EOF'
import json, socket, sys
s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
s.sendall((sys.argv[2] + "\n").encode())
reply = json.loads(s.makefile().readline())
print(json.dumps(reply, ensure_ascii=False)[:500])
if "change" in reply:
    open(sys.argv[3], "w").write(reply["change"]["id"])
EOF
helper() {  # one request to a fresh helper, from the user $1
    rm -f "$T/h.sock"
    AI_CHANGES_ROOT="$T/root" AI_CHANGES_DIR="$T/store" AI_AGENT_CONFIG="$T/agent.toml" \
        AI_CHANGES_RULES="$RULES" "$T/venv/bin/python" -c "
import os, socket
from ai_agent import changesd
s = socket.socket(socket.AF_UNIX); s.bind('$T/h.sock'); os.chmod('$T/h.sock', 0o666); s.listen()
c, _ = s.accept(); changesd.serve(c)" 2>>"$T/helper.log" &
    sleep 1
    setpriv --reuid="$1" --regid="$(id -g "$1")" --clear-groups python3 "$T/client.py" "$T/h.sock" "$2" "$T/out/last-id"
    wait $!
}
helper ai '{"op":"edit","path":"/etc/bluetooth/main.conf","old":"#AutoEnable=true","new":"AutoEnable=true","reason":"prova-changes.sh"}'
edit_id=$(cat "$T/out/last-id" 2>/dev/null)
helper ai '{"op":"create","path":"/etc/systemd/logind.conf.d/50-ai.conf","content":"[Login]\nHandleLidSwitchExternalPower=ignore\n","reason":"prova-changes.sh"}'
helper ai '{"op":"edit","path":"/etc/sudoers","old":"a","new":"b","reason":"ska nekas"}'
helper "$OWNER" '{"op":"edit","path":"/etc/bluetooth/main.conf","old":"Name=prov","new":"Name=x","reason":"ska nekas av polkit"}'
helper ai "{\"op\":\"undo\",\"id\":\"$edit_id\",\"reason\":\"prova-changes.sh\"}"
echo "-- filen efter ändring och ångring (ska ha #AutoEnable=true kvar):"
cat "$T/root/etc/bluetooth/main.conf"
echo "-- skapad fil:"
ls -l "$T/root/etc/systemd/logind.conf.d/"
echo "-- ai-changes list:"
AI_CHANGES_DIR="$T/store" "$T/venv/bin/ai-changes"
echo "-- hjälparens loggrader:"
cat "$T/helper.log"

echo "== 4. utan snapshot-layout (require_snapshot = true): ska nekas"
printf '[changes]\nrequire_snapshot = true\n' > "$T/agent.toml"
helper ai '{"op":"edit","path":"/etc/bluetooth/main.conf","old":"Name=prov","new":"Name=x","reason":"ska nekas utan snapshot"}'
grep -q 'Name=prov' "$T/root/etc/bluetooth/main.conf" && echo "filen orörd: ok"
