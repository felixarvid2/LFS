import pytest

from ai_agent import goose_launcher as gl
from ai_agent.config import AgentConfig, ConfigError, load_config, parse_config


def test_defaults_when_file_missing(tmp_path):
    cfg = load_config(tmp_path / "missing.toml")
    assert cfg.provider.type == "anthropic"
    assert cfg.provider.model == "claude-opus-5-5"
    assert cfg.goose.mode == "approve"


def test_example_config_parses():
    from pathlib import Path
    example = Path(__file__).resolve().parents[2] / "system/ai/agent.toml"
    cfg = load_config(example)
    assert cfg.provider.type == "anthropic"


@pytest.mark.parametrize("data, message", [
    ({"provider": {"type": "nope"}}, "type must be"),
    ({"provider": {"type": "openai-compatible"}}, "needs base_url"),
    ({"provider": {"modle": "x"}}, "unknown keys"),
    ({"goose": {"mode": "yolo"}}, "mode must be"),
    ({"extra": {}}, "unknown sections"),
])
def test_invalid_config(data, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(data)


@pytest.fixture
def creds(tmp_path, monkeypatch):
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    (tmp_path / "goose-secret").write_text("s3cret\n")
    return tmp_path


def test_anthropic_env(creds):
    (creds / "api-key").write_text("sk-ant-test\n")
    env = gl.build_env(AgentConfig(), {"PATH": "/usr/bin"})
    assert env["GOOSE_PROVIDER"] == "anthropic"
    assert env["GOOSE_MODEL"] == "claude-opus-5-5"
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-test"
    assert env["GOOSE_SERVER__SECRET_KEY"] == "s3cret"
    assert env["GOOSE_DISABLE_KEYRING"] == "1"
    assert env["GOOSE_TELEMETRY_OFF"] == "1"
    assert env["GOOSE_MODE"] == "approve"
    assert env["PATH"] == "/usr/bin"


def test_missing_api_key_is_explained(creds):
    with pytest.raises(gl.LaunchError, match="systemd-creds encrypt --name=api-key"):
        gl.build_env(AgentConfig(), {})


def test_local_provider_needs_no_key(creds):
    cfg = parse_config({"provider": {"type": "local", "model": "qwen"}})
    env = gl.build_env(cfg, {})
    assert env["GOOSE_PROVIDER"] == "openai"
    assert env["OPENAI_HOST"] == "http://127.0.0.1:8080"
    assert env["OPENAI_API_KEY"] == "local"


def test_openai_compatible(creds):
    (creds / "api-key").write_text("k")
    cfg = parse_config({"provider": {"type": "openai-compatible", "model": "m",
                                     "base_url": "https://api.example.com",
                                     "base_path": "v1/chat/completions"}})
    env = gl.build_env(cfg, {})
    assert env["OPENAI_HOST"] == "https://api.example.com"
    assert env["OPENAI_BASE_PATH"] == "v1/chat/completions"
    assert env["OPENAI_API_KEY"] == "k"


def test_command():
    cfg = parse_config({"goose": {"port": 4000, "builtins": ["memory"]}})
    assert gl.build_command(cfg, "/usr/bin/goose") == [
        "/usr/bin/goose", "serve", "--host", "127.0.0.1", "--port", "4000",
        "--with-builtin", "memory"]
