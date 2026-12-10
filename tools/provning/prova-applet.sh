#!/usr/bin/bash
# Build the AI agent's panel applet and try it under Pop!_OS COSMIC
# (A8 in docs/att-prova.md). Needs the agent from A5: ai-goose running and you
# in the group ai-users.
#   1. cargo build of agent/cosmic-applet-ai (needs libxkbcommon-dev)
#   2. the unit tests
#   3. cosmic-applet-ai --check: connect and open a session like the applet
#   4. --check with a question: the answer from the real model (approval
#      questions are refused)
#   5. install into /usr/local (sudo), so that it can be added to the panel
# The answer in the results file can name services and devices: read it
# before you push it.
#
#   bash tools/provning/prova-applet.sh            build, check, install
#   bash tools/provning/prova-applet.sh --remove   remove from /usr/local
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SRC="$REPO/agent/cosmic-applet-ai"
OUT="$REPO/tools/provning/resultat-applet.txt"
BIN=/usr/local/bin/cosmic-applet-ai
DESKTOP=/usr/local/share/applications/lfs.ainative.CosmicAppletAi.desktop

[ "$(id -u)" -ne 0 ] || { echo "kör som ditt vanliga konto (sudo används bara för installationen)"; exit 1; }

if [ "${1:-}" = --remove ]; then
    sudo rm -f "$BIN" "$DESKTOP"
    echo "borttagen. Ta också bort 'AI agent' i Inställningar → Skrivbord → Panel om du lade till den."
    exit 0
fi

command -v cargo >/dev/null || { echo "cargo saknas"; exit 1; }
pkg-config --exists xkbcommon 2>/dev/null || { echo "libxkbcommon-dev saknas: sudo apt install libxkbcommon-dev"; exit 1; }

exec > >(tee "$OUT") 2>&1
echo "== prova-applet $(date -Is) på $(uname -n | sed 's/./x/g') $(uname -r)"
echo "== rustc: $(rustc --version)"

echo "== 1. bygge"
t0=$(date +%s)
(cd "$SRC" && cargo build --release --locked 2>&1 | tail -3) || { echo "BYGGET MISSLYCKADES"; exit 1; }
echo "tid: $(( $(date +%s) - t0 )) s"
readelf -d "$SRC/target/release/cosmic-applet-ai" | grep NEEDED

echo "== 2. enhetstester"
(cd "$SRC" && cargo test --release --locked 2>&1 | grep -E "^test |test result")

echo "== 3. anslutning"
"$SRC/target/release/cosmic-applet-ai" --check; echo "rc=$?"

echo "== 4. en fråga (godkännanden nekas)"
timeout 180 "$SRC/target/release/cosmic-applet-ai" --check "Vilka systemtjänster har misslyckats? Svara kort."
echo "rc=$?"

echo "== 5. installation i /usr/local"
sudo install -Dm755 "$SRC/target/release/cosmic-applet-ai" "$BIN"
sudo install -Dm644 "$SRC/data/lfs.ainative.CosmicAppletAi.desktop" "$DESKTOP"
ls -l "$BIN" "$DESKTOP"
echo
echo "Lägg till appleten: Inställningar → Skrivbord → Panel → Applets → Lägg till → AI agent."
echo "Sedan resten av A8 i docs/att-prova.md. Ta bort med: bash $0 --remove"
