"""ai-approvals: standing approvals in goose's permission.yaml."""

import os

import pytest
import yaml

from ai_agent import approvals as ap


@pytest.fixture
def perms(tmp_path, monkeypatch):
    path = tmp_path / "goose" / "permission.yaml"
    monkeypatch.setattr(ap, "PERMISSIONS", path)
    monkeypatch.setattr(ap, "_restart", lambda no_restart: None)
    monkeypatch.setenv("AI_AGENT_CONFIG", str(tmp_path / "none.toml"))
    return path


def test_known_tools_are_named_as_goose_names_them():
    tools = {t.name: t for t in ap.known_tools()}
    assert tools["actions__restart_service"].read_only is False
    assert tools["systemd__failed_units"].read_only is True
    assert tools["snapshot__create_snapshot"].read_only is False
    assert tools["changes__edit_config"].read_only is False
    assert tools["changes__read_config"].read_only is True
    assert len(tools) > 30


@pytest.mark.parametrize("given", ["actions__restart_service", "restart_service",
                                   "restart service", "actions: restart service",
                                   "Restart_Service", "actions: restart service · cups.service"])
def test_resolve(given):
    assert ap.resolve(given, ap.known_tools()) == "actions__restart_service"


def test_resolve_unknown():
    with pytest.raises(ap.ApprovalError, match="no tool called"):
        ap.resolve("rm_rf", ap.known_tools())


def test_set_choice_keeps_goose_sections():
    data = {"smart_approve": {"always_allow": [], "ask_before": ["x"], "never_allow": []},
            "user": {"always_allow": ["a"], "ask_before": [], "never_allow": ["b"]}}
    out = ap.set_choice(data, "b", "always_allow")
    assert out["user"] == {"always_allow": ["a", "b"], "ask_before": [], "never_allow": []}
    assert out["smart_approve"] == data["smart_approve"]
    assert ap.set_choice(out, "a", None)["user"]["always_allow"] == ["b"]


def test_cli_allow_never_ask_reset(perms, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(ap, "_ai_ids", lambda: None)
    perms.parent.mkdir()
    # goose's own cache must survive our edits.
    perms.write_text("smart_approve:\n  always_allow: []\n  ask_before:\n  - actions__rescan_wifi\n"
                     "  never_allow: []\n")
    assert ap.main(["allow", "restart_service", "connect_network"]) == 0
    assert ap.main(["never", "disconnect network"]) == 0
    data = yaml.safe_load(perms.read_text())
    assert data["user"]["always_allow"] == ["actions__restart_service",
                                            "actions__connect_network"]
    assert data["user"]["never_allow"] == ["actions__disconnect_network"]
    assert data["smart_approve"]["ask_before"] == ["actions__rescan_wifi"]
    assert oct(perms.stat().st_mode & 0o777) == "0o600"
    assert (perms.parent / "permission.yaml.lock").exists()

    capsys.readouterr()
    assert ap.main([]) == 0
    out = capsys.readouterr().out
    assert "goose mode: approve" in out
    line = next(l for l in out.splitlines() if "actions__restart_service" in l)
    assert "changes" in line and "ALWAYS ALLOWED" in line
    line = next(l for l in out.splitlines() if "systemd__failed_units " in l)
    assert "reads" in line and "asks" in line            # approve mode asks for reads too

    assert ap.main(["ask", "restart_service"]) == 0
    assert "actions__restart_service" not in yaml.safe_load(perms.read_text())["user"]["always_allow"]
    assert ap.main(["reset"]) == 0
    assert yaml.safe_load(perms.read_text())["user"] == {
        "always_allow": [], "ask_before": [], "never_allow": []}


def test_smart_approve_default_and_unknown_entries(perms, tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "agent.toml"
    cfg.write_text('[goose]\nmode = "smart_approve"\n')
    monkeypatch.setenv("AI_AGENT_CONFIG", str(cfg))
    perms.parent.mkdir()
    perms.write_text(yaml.safe_dump({"user": {"always_allow": ["load_skill"]}}))
    assert ap.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "runs (reads only)" in next(l for l in out.splitlines() if "systemd__failed_units " in l)
    assert "asks" in next(l for l in out.splitlines() if "actions__restart_service" in l)
    assert "load_skill" in out and "not one of ours" in out


def test_changes_need_root(perms, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert ap.main(["allow", "restart_service"]) == 1
    assert "needs root" in capsys.readouterr().err
    assert not perms.exists()
