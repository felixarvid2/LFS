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
    assert cfg.local.model == "qwen3.5-9b" and cfg.local.gpu == "NVIDIA"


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
    cfg = parse_config({"provider": {"type": "local", "model": "ignored"},
                        "local": {"port": 8099}})
    env = gl.build_env(cfg, {})
    assert env["GOOSE_PROVIDER"] == "openai"
    assert env["GOOSE_MODEL"] == "qwen3.5-9b"          # [local] model is the alias
    assert env["OPENAI_HOST"] == "http://127.0.0.1:8099"
    assert env["OPENAI_API_KEY"] == "local"


def test_local_provider_with_its_own_server(creds):
    cfg = parse_config({"provider": {"type": "local", "model": "mine",
                                     "base_url": "http://127.0.0.1:9000"}})
    env = gl.build_env(cfg, {})
    assert (env["GOOSE_MODEL"], env["OPENAI_HOST"]) == ("mine", "http://127.0.0.1:9000")


def test_ai_local_on_overrides_the_provider(creds, tmp_path):
    """`ai-local on` switches a cloud provider to llama-server, and the API
    key is then neither needed nor handed to goose."""
    flag = tmp_path / "active"
    flag.write_text("qwen3.5-9b\n")
    env = gl.build_env(AgentConfig(), {}, flag)
    assert env["GOOSE_PROVIDER"] == "openai"
    assert env["OPENAI_HOST"] == "http://127.0.0.1:8080"
    assert "ANTHROPIC_API_KEY" not in env
    flag.unlink()
    with pytest.raises(gl.LaunchError, match="api-key"):
        gl.build_env(AgentConfig(), {}, flag)


@pytest.mark.parametrize("local, message", [
    ({"port": 0}, "port"), ({"context": "big"}, "context"), ({"idle_unload": 0}, "not 0"),
    ({"gpu": 5}, "strings"), ({"modell": "x"}, "unknown keys"),
    ({"reasoning": True}, "reasoning"), ({"reasoning": "maybe"}, "reasoning"),
])
def test_invalid_local_config(local, message):
    with pytest.raises(ConfigError, match=message):
        parse_config({"local": local})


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
