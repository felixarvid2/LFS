#!/usr/bin/bash
# Test ai-goose.service as a real system unit on this machine (Pop!_OS):
# user "ai", encrypted credentials, journal access. Everything it installs is
# removed again at the end.
#
#   sudo bash /home/felix/lfs-provning/prova-agent.sh
set -uo pipefail

D=/home/felix/lfs-provning
REPO=/home/felix/LFS
OUT=$D/resultat-agent.txt
OWNER=${SUDO_USER:-felix}
TESTKEY="sk-test-$(openssl rand -hex 8)"

[ "$(id -u)" -eq 0 ] || { echo "kör med sudo"; exit 1; }
[ -x "$D/goose" ] || { echo "$D/goose saknas"; exit 1; }

# Refuse to run if any of this already exists: the cleanup below deletes it.
for p in /etc/ai /opt/ai /var/lib/ai /usr/lib/systemd/system/ai-goose.service \
         /usr/lib/sysusers.d/ai.conf /usr/bin/ai-set-key /usr/local/bin/goose; do
    [ -e "$p" ] && { echo "$p finns redan, avbryter utan att ändra något"; exit 1; }
done
getent passwd ai >/dev/null && { echo "användaren ai finns redan, avbryter"; exit 1; }

llm_pid=
cleanup() {
    echo "== städar"
    systemctl disable --now ai-goose >/dev/null 2>&1
    [ -n "$llm_pid" ] && kill "$llm_pid" 2>/dev/null
    rm -rf /etc/ai /opt/ai /var/lib/ai /etc/systemd/system/ai-goose.service.d
    rm -f /usr/lib/systemd/system/ai-goose.service /usr/lib/sysusers.d/ai.conf \
          /usr/bin/ai-set-key /usr/local/bin/goose
    userdel ai >/dev/null 2>&1
    systemctl daemon-reload
    chown "$OWNER": "$OUT" "$D/llm-agent.log" 2>/dev/null
    echo "klart, resultat i $OUT"
}
trap cleanup EXIT

exec > >(tee "$OUT") 2>&1
echo "# ai-goose.service som systemenhet, $(date -Is), $(uname -r), systemd $(systemctl --version | head -1 | cut -d' ' -f2)"

echo "== installerar"
install -m 0755 "$D/goose" /usr/local/bin/goose
bash "$REPO/system/install-agent.sh" | grep '^==>'
sed -i -e 's/^type = .*/type = "openai-compatible"\nbase_url = "http:\/\/127.0.0.1:18080"/' \
       -e 's/^model = .*/model = "fake-model"/' \
       -e 's/^mode = .*/mode = "smart_approve"/' /etc/ai/agent.toml
printf '%s\n' "$TESTKEY" | ai-set-key >/dev/null && echo "api-key lagrad med ai-set-key"
echo "credential-filer:"; ls -l /etc/ai/credentials
echo "api-key.cred innehåller nyckeln i klartext: $(grep -c "$TESTKEY" /etc/ai/credentials/api-key.cred)"

: > "$D/llm-agent.log"; chown "$OWNER": "$D/llm-agent.log"
sudo -u "$OWNER" "$D/venv/bin/python" "$D/fake_llm.py" "$D/llm-agent.log" journal \
    '{"unit": "ai-goose.service", "since": "-10min", "lines": 5}' &
llm_pid=$!

echo "== startar"
systemctl daemon-reload
systemctl start ai-goose
for i in $(seq 1 40); do curl -fs http://127.0.0.1:3284/health >/dev/null && break; sleep 0.25; done
systemctl show ai-goose -p ActiveState -p SubState -p Result -p User -p NRestarts | tr '\n' ' '; echo
pid=$(systemctl show ai-goose -p MainPID --value)
echo "huvudprocess: $(ps -o user=,group=,supgrp=,comm= -p "$pid")"
grep -E "NoNewPrivs|Seccomp:|CapEff|CapBnd" "/proc/$pid/status" | tr '\n' ' '; echo
echo "health utan hemlighet: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3284/health)"
echo "ACP utan hemlighet (ska vara 401): $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3284/acp)"

echo "== ett verktygsanrop (journal) genom ACP"
secret=$(systemd-creds decrypt --name=goose-secret /etc/ai/credentials/goose-secret.cred -)
sudo -u "$OWNER" env ACP_SECRET="$secret" "$D/venv/bin/python" "$D/acp_client.py" /var/lib/ai 2>&1 | cut -c1-900

echo "== vad modellen fick"
python3 - "$D/llm-agent.log" "$TESTKEY" <<'EOF'
import json, sys
key = sys.argv[2]
for line in open(sys.argv[1]):
    d = json.loads(line)
    if "POST" in d and d["tools"]:
        print("verktyg:", ", ".join(d["tools"]))
        print("API-nyckeln från den krypterade filen nådde modellanropet:",
              d["authorization"] == "Bearer " + key)
        break
else:
    print("inget modellanrop med verktyg registrerades")
EOF

sleep 1
echo "== journalen för enheten"
journalctl -u ai-goose --no-pager -o short --since "-3min" | cut -c1-220 | tail -15
echo "== filer som agenten skapade"
find /var/lib/ai -maxdepth 4 -printf '%u %m %p\n' | head -20
