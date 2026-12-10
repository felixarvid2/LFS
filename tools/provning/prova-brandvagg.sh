#!/usr/bin/bash
# The firewall ruleset (recipes/nftables) under Pop!_OS, A14 in docs/att-prova.md.
# Run as your own user; it asks for sudo. The ruleset is loaded into two
# temporary network namespaces joined by a virtual cable, never into Pop!_OS's
# own firewall:
#   1. the unit tests (venv from "Förberedelse")
#   2. nft -c on the real /etc/nftables.conf from the recipe
#   3. a server behind the firewall: closed, opened by a drop-in file, ping,
#      outgoing connections, and the closed fallback when a file is broken
#
#   sudo apt install nftables iproute2
#   bash tools/provning/prova-brandvagg.sh
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-brandvagg.txt"
VENV="${AIVENV:-/tmp/aivenv}"
R="$REPO/recipes/nftables"
T="$(mktemp -d)"
NFT="$(command -v nft || echo /usr/sbin/nft)"
[ -x "$NFT" ] || { echo "installera nftables först: sudo apt install nftables"; exit 1; }

cleanup() {
    sudo ip netns del ai-fw 2>/dev/null
    sudo ip netns del ai-cl 2>/dev/null
    rm -f "$T"/nftables.d/*.nft "$T"/*.conf
    rmdir "$T/nftables.d" "$T" 2>/dev/null
}
trap cleanup EXIT

exec > >(tee "$OUT") 2>&1
echo "== prova-brandvagg $(date -Is)"
echo "kernel $(uname -r), $("$NFT" --version)"

echo "== 1. enhetstester"
(cd "$REPO/agent" && "$VENV/bin/python" -m pytest -q tests/test_firewall.py 2>&1 | tail -2)

mkdir -p "$T/nftables.d"
sed "s|/etc/nftables.d/|$T/nftables.d/|" "$R/nftables.conf" > "$T/test.conf"

echo "== 2. syntaxkontroll"
sudo "$NFT" -c -f "$T/test.conf" && echo "OK: nftables.conf"
sudo "$NFT" -c -f "$R/fallback.nft" && echo "OK: fallback.nft"

echo "== 3. en server bakom brandväggen"
sudo ip netns add ai-fw && sudo ip netns add ai-cl || exit 1
sudo ip link add ai-vfw type veth peer name ai-vcl
sudo ip link set ai-vfw netns ai-fw && sudo ip link set ai-vcl netns ai-cl
sudo ip -n ai-fw addr add 192.168.77.1/24 dev ai-vfw
sudo ip -n ai-cl addr add 192.168.77.2/24 dev ai-vcl
for ns in ai-fw ai-cl; do sudo ip -n $ns link set lo up; done
sudo ip -n ai-fw link set ai-vfw up && sudo ip -n ai-cl link set ai-vcl up
sudo ip netns exec ai-fw python3 -m http.server 8080 --bind 0.0.0.0 >/dev/null 2>&1 &
sudo ip netns exec ai-fw python3 -m http.server 2222 --bind 0.0.0.0 >/dev/null 2>&1 &
sudo ip netns exec ai-cl python3 -m http.server 9090 --bind 0.0.0.0 >/dev/null 2>&1 &
sleep 1

port() {   # port <nr> <förväntat: OPEN|closed>
    got=$(sudo ip netns exec ai-cl python3 -c "import socket; socket.create_connection(('192.168.77.1', $1), timeout=2)" \
        2>/dev/null && echo OPEN || echo closed)
    [ "$got" = "$2" ] && echo "OK: port $1 $got" || echo "FEL: port $1 $got, väntat $2"
}
load() { sudo ip netns exec ai-fw "$NFT" -f "$T/test.conf"; }

echo "-- utan brandvägg"; port 8080 OPEN; port 2222 OPEN
load; echo "-- med brandväggen"; port 8080 closed; port 2222 closed
if command -v ping >/dev/null; then
    sudo ip netns exec ai-cl ping -c1 -W2 192.168.77.1 >/dev/null && echo "OK: ping svarar" || echo "FEL: ping"
else
    echo "ping saknas: hoppar över"
fi
sudo ip netns exec ai-fw python3 -c "import socket; socket.create_connection(('192.168.77.2', 9090), timeout=2)" \
    && echo "OK: utgående anslutning och svaret" || echo "FEL: utgående anslutning"
cp "$R/examples/local-only.nft" "$T/nftables.d/dev.nft"
load; echo "-- med local-only.nft"; port 8080 OPEN; port 2222 closed
echo "-- reload med ett fel: de gamla reglerna står kvar"
echo "tcp dport 2222 acept" > "$T/nftables.d/broken.nft"
load 2>/dev/null && echo "FEL: felet godtogs" || echo "OK: nft vägrade"
port 8080 OPEN; port 2222 closed
echo "-- start med ett fel: reservreglerna (som nftables.service)"
sudo ip netns exec ai-fw "$NFT" flush ruleset
sudo ip netns exec ai-fw /bin/sh -c "'$NFT' -f '$T/test.conf' 2>/dev/null || { '$NFT' -f '$R/fallback.nft'; exit 1; }" \
    && echo "FEL: tjänsten skulle ha misslyckats" || echo "OK: misslyckades, med reservreglerna"
port 8080 closed
sudo ip netns exec ai-fw python3 -c "import socket; socket.create_connection(('192.168.77.2', 9090), timeout=2)" \
    && echo "OK: utgående fungerar med reservreglerna" || echo "FEL: utgående med reservreglerna"
sudo ip netns pids ai-fw | xargs -r sudo kill
sudo ip netns pids ai-cl | xargs -r sudo kill
echo "== klart: $OUT"
