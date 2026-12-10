#!/usr/bin/bash
# Test the snapshot parts on this machine (Pop!_OS) with the real polkit:
#   1. the snapshot tests against a real btrfs file system on a loop device
#   2. the polkit rule: user "ai" may create snapshots, you may not
#   3. ai-snapshotd as root with real pkcheck, called by a process running
#      as "ai" and by you, snapshotting a btrfs volume on a loop device
# Everything it installs or creates is removed at the end. The root file
# system is not touched (Pop!_OS is usually ext4 anyway).
#
#   sudo bash tools/provning/prova-snapshot.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-snapshot.txt"
OWNER=${SUDO_USER:-}
POLICY=/usr/share/polkit-1/actions/lfs.ainative.snapshot.policy
RULES=/etc/polkit-1/rules.d/50-ai-snapshot.rules

[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -n "$OWNER" ] || { echo "kör med sudo från ditt vanliga konto"; exit 1; }
for p in "$POLICY" "$RULES"; do
    [ -e "$p" ] && { echo "$p finns redan, avbryter utan att ändra något"; exit 1; }
done
for c in pkcheck mkfs.btrfs losetup setpriv python3; do
    command -v $c >/dev/null || { echo "$c saknas (apt install policykit-1 btrfs-progs util-linux python3-venv)"; exit 1; }
done

T=$(mktemp -d /tmp/prova-snapshot.XXXX)
chmod 755 "$T"
created_ai= loop= pids=()
cleanup() {
    echo "== städar"
    for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done
    umount -R "$T/root" 2>/dev/null; umount "$T/top" 2>/dev/null
    [ -n "$loop" ] && losetup -d "$loop"
    rm -f "$POLICY" "$RULES"
    [ -n "$created_ai" ] && userdel ai
    rm -rf "$T"
    chown "$OWNER": "$OUT" 2>/dev/null
    echo "klart, resultat i $OUT"
}
trap cleanup EXIT

exec > >(tee "$OUT") 2>&1
echo "# snapshot-provet, $(date -Is), $(uname -r), $(pkcheck --version), $(btrfs --version | head -1), $(python3 --version)"

echo "== Python-miljö"
python3 -m venv "$T/venv" && "$T/venv/bin/pip" install -q "$REPO/agent[test]" && echo ok

echo "== 1. snapshot-testerna mot riktig btrfs (loop)"
"$T/venv/bin/python" -m pytest -q -rs -p no:cacheprovider "$REPO/agent/tests/test_snapshot.py" 2>&1 | tail -5

echo "== 2. polkit-regeln"
install -Dm644 "$REPO/system/polkit/lfs.ainative.snapshot.policy" "$POLICY"
install -Dm644 "$REPO/system/polkit/50-ai-snapshot.rules" "$RULES"
if ! getent passwd ai >/dev/null; then
    useradd --system --no-create-home --shell /usr/sbin/nologin ai && created_ai=1
    echo "skapade tillfällig användare ai"
fi
sleep 2   # polkitd läser om rules.d när filerna ändras
setpriv --reuid=ai --regid=ai --clear-groups sleep 300 & aipid=$!; pids+=($aipid)
setpriv --reuid="$OWNER" --regid="$(id -g "$OWNER")" --clear-groups sleep 300 & mypid=$!; pids+=($mypid)
sleep 0.5
"$T/venv/bin/python" - "$aipid" "$(id -u ai)" "$mypid" "$(id -u "$OWNER")" "$OWNER" <<'EOF'
import sys
from ai_agent import snapshotd as d
aipid, aiuid, mypid, myuid, me = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
checks = [
    ("ai, skapa (ska vara True)", d.ACTION_CREATE, aipid, aiuid),
    (f"{me}, skapa (ska vara False: kräver lösenord)", d.ACTION_CREATE, mypid, myuid),
    ("ai, annan åtgärd (ska vara False)", "lfs.ainative.snapshot.delete", aipid, aiuid),
]
for label, action, pid, uid in checks:
    print(f"{label}: {d.authorized(action, pid, uid)}")
EOF
for who in ai "$OWNER"; do
    pid=$([ "$who" = ai ] && echo $aipid || echo $mypid)
    pkcheck --action-id lfs.ainative.snapshot.create --process "$pid" >/dev/null 2>&1
    echo "pkcheck för $who: exitkod $? (0 = ja, 1 = nej, 2 = skulle kräva lösenord)"
done

echo "== 3. ai-snapshotd som root med riktig polkit, mot btrfs på loop"
mkdir -p "$T/top" "$T/root"
truncate -s 256M "$T/vol.img"
loop=$(losetup -f --show "$T/vol.img")
mkfs.btrfs -q -f "$loop" && mount "$loop" "$T/top"
for sv in @ @home @snapshots; do btrfs -q subvolume create "$T/top/$sv"; done
umount "$T/top"
mount -o subvol=@ "$loop" "$T/root" && mkdir "$T/root/.snapshots" "$T/root/etc"
mount -o subvol=@snapshots "$loop" "$T/root/.snapshots"
echo legion > "$T/root/etc/hostname"
cat > "$T/helper.py" <<EOF
import functools, os, socket
from pathlib import Path
from ai_agent import snapshot, snapshotd
root = "$T/root"
create = functools.partial(snapshot.agent_create, snapdir=Path(root) / ".snapshots", root=root)
handler = lambda req, pid, uid: snapshotd.handle(req, pid, uid, create=create)  # real pkcheck
srv = socket.socket(socket.AF_UNIX); srv.bind("$T/h.sock"); os.chmod("$T/h.sock", 0o666); srv.listen()
for _ in range(3):
    conn, _ = srv.accept()
    with conn:
        snapshotd.serve(conn, handler)
EOF
"$T/venv/bin/python" "$T/helper.py" 2> "$T/helper.log" & pids+=($!)
sleep 1
ask() {  # who, request
    setpriv --reuid="$1" --regid="$(id -g "$1")" --clear-groups "$T/venv/bin/python" -c "
import json, sys
from ai_agent import snapshot, snapshotd
try:
    print(json.dumps(snapshotd.request(json.loads(sys.argv[1]), '$T/h.sock')['snapshot']['description']))
except snapshot.SnapshotError as e:
    print('nekad:', e)" "$2"
}
echo "ai skapar (ska lyckas):";            ask ai '{"op": "create", "description": "provtest som ai"}'
echo "$OWNER skapar (ska nekas av polkit):"; ask "$OWNER" '{"op": "create", "description": "provtest"}'
echo "ai försöker ta bort (ska nekas):";    ask ai '{"op": "delete", "id": "x"}'
echo "hjälparens logg:"; cat "$T/helper.log"
echo "snapshots på volymen:"; ls "$T/root/.snapshots"
for f in "$T"/root/.snapshots/*/info.json; do cat "$f"; done
