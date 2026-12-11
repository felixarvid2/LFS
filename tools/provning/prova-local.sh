#!/usr/bin/bash
# The local model on the RTX 5060 under Pop!_OS, A10 in docs/att-prova.md.
# Run as your own user, with the venv from "Förberedelse" (/tmp/aivenv):
#   1. builds llama.cpp at the recipe's commit with Vulkan, statically (one
#      binary that can be copied), in ~/.cache/ai-prov
#      (needs: sudo apt install cmake ninja-build glslc libvulkan-dev spirv-headers)
#   2. lists the Vulkan devices and checks that ai-local picks the NVIDIA card
#   3. downloads the model (5.7 GB, checked against its sha256) to
#      ~/.cache/ai-prov/models, unless it is there
#   4. llama-bench: tokens per second on the card
#   5. llama-server with ai-local's own arguments: a question in Swedish, a
#      tool call, and the card's memory use
#   6. stops the server and shows whether the card can sleep again
# Nothing is installed in the system. Remove it all: rm -rf ~/.cache/ai-prov
#
#   bash tools/provning/prova-local.sh [qwen3.5-9b|qwen3.5-2b]
set -uo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$REPO/tools/provning/resultat-local.txt"
VENV="${AIVENV:-/tmp/aivenv}"
MODEL="${1:-qwen3.5-9b}"
W="$HOME/.cache/ai-prov"
PORT=8099
COMMIT=$(sed -n 's/^commit = "\(.*\)"/\1/p' "$REPO/recipes/llama-cpp/recipe.toml")
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO/recipes/llama-cpp/recipe.toml")

[ "$(id -u)" -ne 0 ] || { echo "kör som ditt vanliga konto"; exit 1; }
[ -x "$VENV/bin/python" ] || { echo "$VENV saknas: se Förberedelse i docs/att-prova.md"; exit 1; }
for t in cmake ninja glslc git curl; do
    command -v $t >/dev/null || { echo "$t saknas: sudo apt install cmake ninja-build glslc libvulkan-dev spirv-headers git curl"; exit 1; }
done
mkdir -p "$W"
exec > >(tee "$OUT") 2>&1
echo "== prova-local $(date -Is) på $(uname -r), llama.cpp $VERSION, modell $MODEL"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>&1

echo "== 1. bygge (Vulkan)"
if [ ! -x "$W/llama/build/bin/llama-server" ] || [ "$(git -C "$W/llama" rev-parse HEAD 2>/dev/null)" != "$COMMIT" ]; then
    rm -rf "$W/llama"
    git clone -q --filter=blob:none https://github.com/ggml-org/llama.cpp "$W/llama" && git -C "$W/llama" checkout -q "$COMMIT" || exit 1
    t0=$(date +%s)
    (cd "$W/llama" && cmake -G Ninja -B build -DCMAKE_BUILD_TYPE=Release -DGGML_VULKAN=ON \
        -DGGML_NATIVE=ON -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF \
        -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_IS_DEV=OFF > "$W/cmake.log" 2>&1 \
        && ninja -C build > "$W/ninja.log" 2>&1) || { echo "BYGGET MISSLYCKADES: se $W/cmake.log och $W/ninja.log"; tail -20 "$W/ninja.log"; exit 1; }
    echo "tid: $(( $(date +%s) - t0 )) s"
fi
BIN="$W/llama/build/bin"

echo "== 2. enheter"
"$BIN/llama-server" --list-devices 2>&1 | tail -6
DEV=$(AI_LLAMA_SERVER="$BIN/llama-server" "$VENV/bin/python" -c '
from ai_agent import local
print(local.pick_device(local.list_devices(), "NVIDIA") or "")') || { echo "ai-local hittar inget NVIDIA-kort"; exit 1; }
echo "ai-local väljer: $DEV"

echo "== 3. modellen"
AI_LOCAL_MODELS="$W/models" "$VENV/bin/python" -c "
from ai_agent import local
local.fetch('$MODEL')" || exit 1
MPATH=$(AI_LOCAL_MODELS="$W/models" "$VENV/bin/python" -c "
from ai_agent import local; from ai_agent.config import LocalConfig
print(local.model_path(LocalConfig(model='$MODEL')))")

echo "== 4. llama-bench"
"$BIN/llama-bench" -m "$MPATH" -dev "$DEV" -ngl 999 -p 512 -n 128 2>&1 | grep -E "^\|" 

echo "== 5. llama-server"
ARGV=$(AI_LOCAL_MODELS="$W/models" "$VENV/bin/python" -c "
import shlex
from ai_agent import local; from ai_agent.config import LocalConfig
cfg = LocalConfig(model='$MODEL', port=$PORT)
print(shlex.join(local.server_argv(cfg, local.model_path(cfg), '$DEV', '$BIN/llama-server')))")
echo "$ARGV"
# exec, so that $! is the server itself and not a subshell around it
eval "exec $ARGV" > "$W/server.log" 2>&1 &
SRV=$!
trap 'kill $SRV 2>/dev/null' EXIT
for i in $(seq 120); do
    curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break; sleep 1
done
echo "redo efter ${i} s"
"$VENV/bin/python" - "$PORT" "$MODEL" <<'PY'
import json, sys, time, urllib.request
port, model = sys.argv[1], sys.argv[2]
def chat(messages, tools=None):
    body = {"model": model, "messages": messages, "max_tokens": 2500}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions",
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.load(r)
    return out, time.time() - t
out, s = chat([{"role": "user", "content": "Svara kort på svenska: vad gör systemd-resolved?"}])
msg = out["choices"][0]["message"]
print(f"-- svar på svenska ({s:.1f} s, {out['usage']['completion_tokens']} tokens, "
      f"varav resonemang {len(msg.get('reasoning_content') or '')} tecken):\n{(msg.get('content') or '')[:600]}")
tools = [{"type": "function", "function": {
    "name": "unit_status", "description": "Status of a systemd unit",
    "parameters": {"type": "object", "properties": {"unit": {"type": "string"}},
                   "required": ["unit"]}}}]
out, s = chat([{"role": "user", "content": "Why is bluetooth not working? Check the service."}], tools)
calls = out["choices"][0]["message"].get("tool_calls") or []
print(f"-- verktygsanrop ({s:.1f} s): " +
      (", ".join(f"{c['function']['name']}({c['function']['arguments']})" for c in calls) or "INGET"))
print("-- timings:", json.dumps(out.get("timings", {}))[:300])
PY
nvidia-smi --query-gpu=memory.used,power.draw,pstate --format=csv 2>&1

echo "== 6. servern stoppas"
kill $SRV; wait $SRV 2>/dev/null
sleep 15
for d in /sys/bus/pci/devices/*; do
    [ "$(cat $d/vendor 2>/dev/null)" = 0x10de ] && [ -e $d/power/runtime_status ] \
        && echo "$(basename $d): $(cat $d/power/runtime_status)"
done
echo "klart. Allt ligger i $W (ta bort med rm -rf $W)"
