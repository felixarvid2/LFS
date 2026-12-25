"""The local model: llama.cpp's llama-server on the RTX 5060, as the agent's
fallback when the network (or the provider) is down.

    sudo ai-local fetch        download the model in agent.toml [local]
    sudo ai-local on           start ai-llm.service and switch the agent to it
    sudo ai-local off          back to the provider in [provider]
    ai-local status            which model is used, and is it loaded
    ai-local devices           the GPUs llama-server can use
    ai-local models            the models `fetch` knows

`on` lasts until `off` or the next boot (a flag in /run). For the local
model permanently, set [provider] type = "local" in agent.toml and
`systemctl enable ai-llm`.

ai-llm.service runs `ai-local serve` as the user ai-llm: it picks the
Vulkan device whose name contains [local] gpu (the NVIDIA card, not the
iGPU) and execs llama-server, bound to 127.0.0.1 only. Models are pinned by
sha256, like lpkg's sources, and kept in /var/lib/ai-llm/models.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import AgentConfig, ConfigError, LocalConfig, load_config

MODELS_DIR = Path(os.environ.get("AI_LOCAL_MODELS", "/var/lib/ai-llm/models"))
# The graphics mode of this start (recipes/gpu-mode).
GPU_MODE = Path("/run/gpu-mode/boot")
FLAG = Path(os.environ.get("AI_LOCAL_FLAG", "/run/ai-local/active"))
LLAMA_SERVER = os.environ.get("AI_LLAMA_SERVER", "/usr/bin/llama-server")
SERVICE = "ai-llm.service"
AGENT = "ai-goose.service"
CHUNK = 1 << 20


@dataclass(frozen=True)
class Model:
    file: str
    url: str
    sha256: str
    size: int
    note: str


# Q4_K_M: the smallest quantization that keeps tool calls reliable. Pinned to
# a revision of the repository, like a recipe's commit.
_HF = "https://huggingface.co/unsloth/{repo}/resolve/{rev}/{file}"
MODELS: dict[str, Model] = {
    "qwen3.5-9b": Model(
        "Qwen3.5-9B-Q4_K_M.gguf",
        _HF.format(repo="Qwen3.5-9B-GGUF", rev="3885219b6810b007914f3a7950a8d1b469d598a5",
                   file="Qwen3.5-9B-Q4_K_M.gguf"),
        "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8", 5680522464,
        "Apache-2.0. Fits the RTX 5060's 8 GB with a 32k context. The default"),
    "qwen3.5-2b": Model(
        "Qwen3.5-2B-Q4_K_M.gguf",
        _HF.format(repo="Qwen3.5-2B-GGUF", rev="f6d5376be1edb4d416d56da11e5397a961aca8ae",
                   file="Qwen3.5-2B-Q4_K_M.gguf"),
        "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223", 1280835840,
        "Apache-2.0. Small and fast, also on the CPU, but weak with tools"),
}


class LocalError(Exception):
    pass


# --- which model, which device ---------------------------------------------------

def model_path(local: LocalConfig, models_dir: Path | None = None) -> Path:
    """[local] model is a name from MODELS or a path to a .gguf file."""
    if local.model in MODELS:
        return (models_dir or MODELS_DIR) / MODELS[local.model].file
    path = Path(local.model)
    if not path.is_absolute() or path.suffix != ".gguf":
        raise LocalError(f"[local] model must be one of {', '.join(MODELS)} "
                         f"or an absolute path to a .gguf file, not {local.model!r}")
    return path


def alias(local: LocalConfig) -> str:
    """The model's name in the API (what goose asks for)."""
    return local.model if local.model in MODELS else Path(local.model).stem


_DEVICE = re.compile(r"^\s*(?P<id>[A-Za-z]+\d+):\s*(?P<name>.+?)(?:\s*\((?P<mem>[^)]*)\))?\s*$")


def parse_devices(text: str) -> list[dict]:
    """`llama-server --list-devices`: lines like
    '  Vulkan0: NVIDIA GeForce RTX 5060 Laptop GPU (8151 MiB, 7900 MiB free)'."""
    out = []
    for line in text.splitlines():
        m = _DEVICE.match(line)
        if m and not line.lower().startswith("available devices"):
            out.append({"id": m["id"], "name": m["name"], "memory": m["mem"] or ""})
    return out


def list_devices(server: str = LLAMA_SERVER, run=subprocess.run) -> list[dict]:
    try:
        proc = run([server, "--list-devices"], capture_output=True, text=True, timeout=60)
    except FileNotFoundError as exc:
        raise LocalError(f"{server} is not installed: lpkg install llama-cpp") from exc
    return parse_devices(proc.stdout + "\n" + proc.stderr)


def pick_device(devices: list[dict], gpu: str) -> str | None:
    """The device whose name contains `gpu` (case ignored); None = let
    llama.cpp use all of them. No match is an error: running on the iGPU or
    the CPU instead would be silently slow."""
    if not gpu:
        return None
    for d in devices:
        if gpu.lower() in d["name"].lower():
            return d["id"]
    names = "; ".join(f"{d['id']}: {d['name']}" for d in devices) or "none"
    try:
        off = GPU_MODE.read_text().strip() == "amd"
    except OSError:
        off = False
    hint = ("The graphics mode is amd, so the NVIDIA card is switched off: "
            "sudo gpu-mode set hybrid, and restart" if off else "Is the NVIDIA driver loaded?")
    raise LocalError(f"no device matches [local] gpu = {gpu!r} (devices: {names}). "
                     f"{hint}. Set gpu = \"\" to use any device".replace("?.", "?"))


def server_argv(local: LocalConfig, model: Path, device: str | None,
                server: str = LLAMA_SERVER) -> list[str]:
    argv = [server, "--model", str(model), "--alias", alias(local),
            "--host", "127.0.0.1", "--port", str(local.port),
            "--ctx-size", str(local.context), "--n-gpu-layers", "999",
            # Tool calls need the model's own chat template.
            "--jinja", "--no-webui", "--offline",
            # Let the GPU sleep: unload the model after this much idle time.
            "--sleep-idle-seconds", str(local.idle_unload),
            # Thinking first made answers take 15-40 s on the laptop.
            "--reasoning", local.reasoning]
    if device:
        argv += ["--device", device]
    return argv


def serve(cfg: AgentConfig) -> list[str]:
    """What ai-llm.service runs (then exec'd)."""
    model = model_path(cfg.local)
    if not model.is_file():
        raise LocalError(f"{model} is missing: sudo ai-local fetch")
    device = pick_device(list_devices(), cfg.local.gpu) if cfg.local.gpu else None
    return server_argv(cfg.local, model, device)


# --- fetching a model ------------------------------------------------------------

def fetch(name: str, models_dir: Path | None = None, opener=urllib.request.urlopen,
          out=None) -> Path:
    out = out or sys.stdout
    if name not in MODELS:
        raise LocalError(f"unknown model {name!r}; known: {', '.join(MODELS)}. "
                         "A model of your own: put the .gguf file anywhere and give "
                         "its path as [local] model")
    m = MODELS[name]
    models_dir = models_dir or MODELS_DIR
    dest = models_dir / m.file
    if dest.is_file() and dest.stat().st_size == m.size:
        print(f"{dest} is already there", file=out)
        return dest
    models_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(models_dir).free
    if free < m.size + (1 << 30):
        raise LocalError(f"{m.size / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free in {models_dir}")
    fd, tmp = tempfile.mkstemp(dir=models_dir, prefix=f".{m.file}.")
    digest, done, shown = hashlib.sha256(), 0, -1
    try:
        with os.fdopen(fd, "wb") as f, opener(m.url) as resp:
            while chunk := resp.read(CHUNK):
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                pct = 100 * done // m.size
                if pct != shown and pct % 5 == 0:
                    print(f"\r{m.file}: {pct} % of {m.size / 1e9:.1f} GB", end="", file=out,
                          flush=True)
                    shown = pct
        print(file=out)
        if digest.hexdigest() != m.sha256:
            raise LocalError(f"sha256 mismatch for {m.file}: got {digest.hexdigest()}, "
                             f"expected {m.sha256}. Nothing was kept")
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"{dest}: sha256 ok", file=out)
    return dest


# --- switching the agent -----------------------------------------------------------

def active(flag: Path | None = None) -> bool:
    """Whether `ai-local on` is in force (read by ai-goose-start)."""
    return (flag or FLAG).is_file()


def health(port: int, opener=urllib.request.urlopen) -> str:
    """llama-server's /health: 'ok', 'loading', or why it cannot be reached."""
    try:
        with opener(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
            return json.loads(resp.read() or b"{}").get("status", "ok")
    except urllib.error.HTTPError as exc:      # 503 while the model loads
        try:
            return json.loads(exc.read() or b"{}").get("error", {}).get("message", "loading")
        except (ValueError, AttributeError):
            return "loading"
    except (OSError, ValueError) as exc:
        return f"not reachable ({exc})"


def systemctl(*args: str, run=subprocess.run) -> None:
    proc = run(["systemctl", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise LocalError(f"systemctl {' '.join(args)}: {proc.stderr.strip()}")


def switch_on(cfg: AgentConfig, flag: Path | None = None, run=subprocess.run,
              opener=urllib.request.urlopen, wait: int = 300, sleep=time.sleep,
              out=None) -> None:
    out = out or sys.stdout
    flag = flag or FLAG
    path = model_path(cfg.local)
    if not path.is_file():
        raise LocalError(f"{path} is missing: sudo ai-local fetch")
    systemctl("start", SERVICE, run=run)
    print(f"waiting for {alias(cfg.local)} to load …", file=out, flush=True)
    for _ in range(wait):
        state = health(cfg.local.port, opener)
        if state == "ok":
            break
        sleep(1)
    else:
        raise LocalError(f"llama-server did not get ready in {wait} s ({state}): "
                         f"journalctl -u {SERVICE}")
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(f"{alias(cfg.local)}\n")
    systemctl("restart", AGENT, run=run)
    print(f"the agent now uses the local model {alias(cfg.local)} until `ai-local off` "
          "or the next boot. Its conversations start afresh.", file=out)


def switch_off(cfg: AgentConfig, flag: Path | None = None, run=subprocess.run,
               out=None) -> None:
    out = out or sys.stdout
    flag = flag or FLAG
    flag.unlink(missing_ok=True)
    systemctl("restart", AGENT, run=run)
    if cfg.provider.type != "local":
        systemctl("stop", SERVICE, run=run)
    print(f"the agent uses its provider again ({cfg.provider.type}, {cfg.provider.model})",
          file=out)


def status(cfg: AgentConfig, out=None, opener=urllib.request.urlopen) -> None:
    out = out or sys.stdout
    using_local = active() or cfg.provider.type == "local"
    print(f"agent uses: {'the local model' if using_local else cfg.provider.type}"
          f"{' (ai-local on)' if active() else ''}", file=out)
    try:
        path = model_path(cfg.local)
        present = "present" if path.is_file() else "missing: sudo ai-local fetch"
        print(f"local model: {alias(cfg.local)} ({path}, {present})", file=out)
    except LocalError as exc:
        print(f"local model: {exc}", file=out)
    print(f"llama-server on 127.0.0.1:{cfg.local.port}: {health(cfg.local.port, opener)}",
          file=out)


# --- command line ---------------------------------------------------------------

def _need_root(what: str) -> None:
    if os.geteuid() != 0:
        raise LocalError(f"{what} needs root: sudo ai-local {what}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-local", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status", help="which model the agent uses (the default)")
    f = sub.add_parser("fetch", help="download a model (default: [local] model)")
    f.add_argument("name", nargs="?")
    sub.add_parser("on", help="switch the agent to the local model")
    sub.add_parser("off", help="switch the agent back to its provider")
    sub.add_parser("devices", help="the devices llama-server can use")
    sub.add_parser("models", help="the models fetch knows")
    sub.add_parser("serve", help="(ai-llm.service) start llama-server")
    args = p.parse_args(argv)
    try:
        cfg = load_config()
        if args.cmd == "fetch":
            _need_root("fetch")
            fetch(args.name or cfg.local.model)
        elif args.cmd == "on":
            _need_root("on")
            switch_on(cfg)
        elif args.cmd == "off":
            _need_root("off")
            switch_off(cfg)
        elif args.cmd == "devices":
            for d in list_devices():
                mark = "  <- [local] gpu" if cfg.local.gpu and cfg.local.gpu.lower() in \
                    d["name"].lower() else ""
                print(f"{d['id']}: {d['name']} ({d['memory']}){mark}")
        elif args.cmd == "models":
            for name, m in MODELS.items():
                print(f"{name}: {m.file}, {m.size / 1e9:.1f} GB. {m.note}")
        elif args.cmd == "serve":
            argv = serve(cfg)
            print("ai-local: " + " ".join(argv), file=sys.stderr, flush=True)
            os.execv(argv[0], argv)
        else:
            status(cfg)
    except (ConfigError, LocalError) as exc:
        print(f"ai-local: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
