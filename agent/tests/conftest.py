import pytest


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    # Never read the real /etc/ai/agent.toml during tests.
    monkeypatch.setenv("AI_AGENT_CONFIG", str(tmp_path / "no-agent.toml"))
    # Nor the real `ai-local on` flag.
    from ai_agent import local
    monkeypatch.setattr(local, "FLAG", tmp_path / "no-ai-local-flag")
    # Nor real fetched security advisories.
    monkeypatch.setenv("AI_ADVISORIES", str(tmp_path / "no-advisories/advisories.json"))
