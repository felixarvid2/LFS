"""ai-local: model choice, device choice, llama-server's command line,
fetching with sha256, and switching the agent on and off."""

import hashlib
import io
import json
import subprocess
import urllib.error
from pathlib import Path

import pytest

from ai_agent import local
from ai_agent.config import AgentConfig, LocalConfig, parse_config

DEVICES = """ggml_vulkan: Found 2 Vulkan devices:
ggml_vulkan: 0 = AMD Radeon 880M (RADV GFX1150) | uma: 1 | fp16: 1
ggml_vulkan: 1 = NVIDIA GeForce RTX 5060 Laptop GPU (NVIDIA) | uma: 0 | fp16: 1
Available devices:
  Vulkan0: AMD Radeon 880M (RADV GFX1150) (16384 MiB, 12000 MiB free)
  Vulkan1: NVIDIA GeForce RTX 5060 Laptop GPU (8151 MiB, 7900 MiB free)
"""


def test_parse_and_pick_devices():
    devices = local.parse_devices(DEVICES)
    assert [d["id"] for d in devices] == ["Vulkan0", "Vulkan1"]
    assert devices[1]["name"] == "NVIDIA GeForce RTX 5060 Laptop GPU"
    assert devices[1]["memory"] == "8151 MiB, 7900 MiB free"
    assert local.pick_device(devices, "nvidia") == "Vulkan1"
    assert local.pick_device(devices, "") is None
    with pytest.raises(local.LocalError, match="Is the NVIDIA driver loaded"):
        local.pick_device(devices[:1], "NVIDIA")


def test_says_when_the_card_is_switched_off(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "GPU_MODE", tmp_path / "boot")
    with pytest.raises(local.LocalError, match="driver loaded\\? Set gpu"):
        local.pick_device([], "NVIDIA")
    (tmp_path / "boot").write_text("amd\n")
    with pytest.raises(local.LocalError, match="sudo gpu-mode set hybrid, and restart\\. Set"):
        local.pick_device([], "NVIDIA")


def test_list_devices_reads_stdout_and_stderr():
    run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", DEVICES)  # noqa: E731
    assert len(local.list_devices("llama-server", run)) == 2

    def missing(argv, **kw):
        raise FileNotFoundError(argv[0])
    with pytest.raises(local.LocalError, match="lpkg install llama-cpp"):
        local.list_devices("llama-server", missing)


def test_model_path_and_alias(tmp_path):
    cfg = LocalConfig()
    assert local.model_path(cfg, tmp_path) == tmp_path / "Qwen3.5-9B-Q4_K_M.gguf"
    assert local.alias(cfg) == "qwen3.5-9b"
    own = LocalConfig(model="/srv/models/My-Model.Q5.gguf")
    assert local.model_path(own) == Path("/srv/models/My-Model.Q5.gguf")
    assert local.alias(own) == "My-Model.Q5"
    for bad in ("llama-70b", "relative.gguf", "/etc/passwd"):
        with pytest.raises(local.LocalError, match="must be one of"):
            local.model_path(LocalConfig(model=bad))


def test_models_are_pinned():
    for m in local.MODELS.values():
        assert len(m.sha256) == 64 and m.size > 10 ** 8
        assert "/resolve/" in m.url and m.url.endswith(m.file)
        rev = m.url.split("/resolve/")[1].split("/")[0]
        assert len(rev) == 40, "pinned to a revision, not a branch"


def test_server_argv():
    argv = local.server_argv(LocalConfig(port=8099, context=8192, idle_unload=300),
                             Path("/m/x.gguf"), "Vulkan1", "/usr/bin/llama-server")
    text = " ".join(argv)
    assert argv[0] == "/usr/bin/llama-server"
    assert "--host 127.0.0.1 --port 8099" in text      # never on the network
    assert "--ctx-size 8192" in text and "--jinja" in text and "--offline" in text
    assert "--no-webui" in text and "--sleep-idle-seconds 300" in text
    assert "--reasoning off" in text                   # the default: answers at once
    assert "--reasoning on" in " ".join(local.server_argv(
        LocalConfig(reasoning="on"), Path("/m/x.gguf"), None))
    assert argv[-2:] == ["--device", "Vulkan1"]
    assert "--device" not in local.server_argv(LocalConfig(), Path("/m/x.gguf"), None)


def test_serve_needs_the_model(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MODELS_DIR", tmp_path)
    with pytest.raises(local.LocalError, match="sudo ai-local fetch"):
        local.serve(AgentConfig())
    (tmp_path / "Qwen3.5-9B-Q4_K_M.gguf").write_bytes(b"gguf")
    monkeypatch.setattr(local, "list_devices", lambda: local.parse_devices(DEVICES))
    argv = local.serve(AgentConfig())
    assert argv[-1] == "Vulkan1" and str(tmp_path) in argv[2]


class Body(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_model(monkeypatch, data: bytes, sha: str | None = None):
    m = local.Model("tiny.gguf", "https://example.invalid/tiny.gguf",
                    sha or hashlib.sha256(data).hexdigest(), len(data), "test")
    monkeypatch.setitem(local.MODELS, "tiny", m)
    monkeypatch.setattr(local, "CHUNK", 3)
    return m


def test_fetch_verifies_sha256(tmp_path, monkeypatch):
    data = b"GGUF and some weights"
    fake_model(monkeypatch, data)
    opened = []
    out = io.StringIO()
    dest = local.fetch("tiny", tmp_path, lambda url: opened.append(url) or Body(data), out)
    assert dest.read_bytes() == data and dest.stat().st_mode & 0o777 == 0o644
    assert opened == ["https://example.invalid/tiny.gguf"] and "sha256 ok" in out.getvalue()
    # Already there: not downloaded again.
    local.fetch("tiny", tmp_path, lambda url: pytest.fail("downloaded again"), io.StringIO())


def test_fetch_refuses_a_wrong_file(tmp_path, monkeypatch):
    fake_model(monkeypatch, b"the real one", sha="0" * 64)
    with pytest.raises(local.LocalError, match="sha256 mismatch"):
        local.fetch("tiny", tmp_path, lambda url: Body(b"the real one"), io.StringIO())
    assert list(tmp_path.iterdir()) == []          # no partial file kept
    with pytest.raises(local.LocalError, match="unknown model"):
        local.fetch("gpt-17", tmp_path)


def test_health():
    assert local.health(1, lambda url, timeout: Body(b'{"status": "ok"}')) == "ok"

    def loading(url, timeout):
        raise urllib.error.HTTPError(url, 503, "x", {}, io.BytesIO(
            json.dumps({"error": {"message": "Loading model"}}).encode()))
    assert local.health(1, loading) == "Loading model"

    def refused(url, timeout):
        raise ConnectionRefusedError("refused")
    assert local.health(1, refused).startswith("not reachable")


def test_switch_on_and_off(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MODELS_DIR", tmp_path)
    (tmp_path / "Qwen3.5-9B-Q4_K_M.gguf").write_bytes(b"gguf")
    flag = tmp_path / "run/active"
    calls = []
    run = lambda argv, **kw: calls.append(argv[1:]) or subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731
    answers = iter(["Loading model", "Loading model", "ok"])
    out = io.StringIO()
    local.switch_on(AgentConfig(), flag, run, lambda url, timeout: Body(
        json.dumps({"status": next(answers)}).encode()), sleep=lambda s: None, out=out)
    assert calls == [["start", "ai-llm.service"], ["restart", "ai-goose.service"]]
    assert flag.read_text() == "qwen3.5-9b\n" and local.active(flag)
    calls.clear()
    local.switch_off(AgentConfig(), flag, run, out=out)
    assert not flag.exists()
    assert calls == [["restart", "ai-goose.service"], ["stop", "ai-llm.service"]]
    # With the local model as the provider, off leaves the server running.
    calls.clear()
    local.switch_off(parse_config({"provider": {"type": "local"}}), flag, run, out=out)
    assert calls == [["restart", "ai-goose.service"]]


def test_switch_on_gives_up(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MODELS_DIR", tmp_path)
    (tmp_path / "Qwen3.5-9B-Q4_K_M.gguf").write_bytes(b"gguf")
    flag = tmp_path / "active"
    run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731

    def refused(url, timeout):
        raise ConnectionRefusedError("refused")
    with pytest.raises(local.LocalError, match="journalctl -u ai-llm.service"):
        local.switch_on(AgentConfig(), flag, run, refused, wait=3, sleep=lambda s: None,
                        out=io.StringIO())
    assert not flag.exists()           # the agent was not switched


def test_switch_on_without_model(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "MODELS_DIR", tmp_path)
    with pytest.raises(local.LocalError, match="ai-local fetch"):
        local.switch_on(AgentConfig(), tmp_path / "f", lambda *a, **k: pytest.fail("ran"))


def test_cli(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(local, "MODELS_DIR", tmp_path)
    assert local.main(["models"]) == 0
    assert "qwen3.5-9b: Qwen3.5-9B-Q4_K_M.gguf, 5.7 GB" in capsys.readouterr().out
    monkeypatch.setattr(local.os, "geteuid", lambda: 1000)
    assert local.main(["on"]) == 1
    assert "sudo ai-local on" in capsys.readouterr().err
    monkeypatch.setattr(local, "health", lambda port, opener=None: "not reachable (refused)")
    assert local.main([]) == 0
    out = capsys.readouterr().out
    assert "agent uses: anthropic" in out and "missing: sudo ai-local fetch" in out
