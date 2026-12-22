"""ai-log-admin (the root half of "Agentens logg") and who may read a diff."""

import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

from ai_agent import approvals, changes, log_admin

SYSTEM = Path(__file__).resolve().parents[2] / "system"
POLICY = SYSTEM / "polkit/lfs.ainative.log.policy"


@pytest.fixture
def machine(tmp_path, monkeypatch):
    root, store = tmp_path / "root", tmp_path / "store"
    (root / "etc/bluetooth").mkdir(parents=True)
    for d in (root, root / "etc", root / "etc/bluetooth"):
        d.chmod(0o755)
    monkeypatch.setattr(changes, "ROOT", root)
    monkeypatch.setattr(changes, "STORE", store)
    monkeypatch.setattr(approvals, "PERMISSIONS", tmp_path / "goose/permission.yaml")
    monkeypatch.setattr(approvals, "_ai_ids", lambda: None)
    monkeypatch.setenv("AI_AGENT_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("PKEXEC_UID", "0")
    return root


def change(root, path, after, mode=0o644, before="a=1\n"):
    f = root / path.lstrip("/")
    f.write_text(before)
    f.chmod(mode)
    st = changes.check_target(path, root)
    changes.write_file(path, after, root, changes.owner_of(st))
    return changes.record(path, before, after, "why", st, "agent", None)["id"]


def call(capsys, *argv):
    code = log_admin.main(list(argv))
    reply = json.loads(capsys.readouterr().out)
    assert code == (1 if "error" in reply else 0)
    return reply


def mode(change_id, name="diff"):
    return os.stat(changes.STORE / change_id / name).st_mode & 0o777


def test_a_diff_is_as_secret_as_the_file(machine):
    open_file = change(machine, "/etc/bluetooth/main.conf", "a=2\n")
    secret = change(machine, "/etc/bluetooth/input.conf", "a=2\n", 0o600)
    assert mode(open_file) == 0o644 and mode(open_file, "before") == 0o600
    assert mode(secret) == 0o600
    new = changes.record("/etc/bluetooth/new.conf", None, "x\n", "r", None, "agent", None)["id"]
    assert mode(new) == 0o644
    # Readable itself, but in a directory that is closed
    (machine / "etc/bluetooth").chmod(0o700)
    assert mode(change(machine, "/etc/bluetooth/main.conf", "a=3\n")) == 0o600


def test_diff_and_undo(machine, capsys):
    i = change(machine, "/etc/bluetooth/main.conf", "a=2\n", 0o640)
    assert "+a=2" in call(capsys, "diff", i)["diff"]
    r = call(capsys, "undo", i)
    assert r["path"] == "/etc/bluetooth/main.conf"
    f = machine / "etc/bluetooth/main.conf"
    assert f.read_text() == "a=1\n" and f.stat().st_mode & 0o777 == 0o640
    rec = changes.get(r["id"])
    assert (rec["undoes"], rec["by"]) == (i, "root")
    assert "has changed since" in call(capsys, "undo", i)["error"]
    # The undo can itself be undone
    call(capsys, "undo", r["id"])
    assert f.read_text() == "a=2\n"
    for bad in ("../../etc", "20200101-000000"):
        assert "error" in call(capsys, "diff", bad)
        assert "error" in call(capsys, "undo", bad)


def test_undoing_the_removal_of_a_secret_file_keeps_it_secret(machine, capsys):
    path = "/etc/bluetooth/main.conf"
    f = machine / path.lstrip("/")
    f.write_text("psk=x\n")
    f.chmod(0o600)
    st = changes.check_target(path, machine)
    f.unlink()
    i = changes.record(path, "psk=x\n", None, "why", st, "agent", None)["id"]
    r = call(capsys, "undo", i)
    assert f.read_text() == "psk=x\n" and f.stat().st_mode & 0o777 == 0o600
    assert mode(r["id"]) == 0o600


def test_undoing_a_created_file_removes_it(machine, capsys):
    changes.write_file("/etc/bluetooth/new.conf", "x\n", machine)
    i = changes.record("/etc/bluetooth/new.conf", None, "x\n", "r", None, "agent", None)["id"]
    r = call(capsys, "undo", i)
    assert not (machine / "etc/bluetooth/new.conf").exists()
    assert changes.get(r["id"])["removed"] is True


def test_approvals_and_approve(machine, capsys, monkeypatch):
    r = call(capsys, "approvals")
    assert r["mode"] == "approve" and r["others"] == []
    tools = {t["name"]: t for t in r["tools"]}
    assert tools["actions__restart_service"]["choice"] is None
    assert tools["actions__restart_service"]["asks"] is True

    ran = []

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    pairs = ["actions__restart_service=allow", "actions__connect_network=never"]
    assert log_admin.approve(pairs, run) == {"saved": 2, "restarted": True}
    assert ran == [["systemctl", "try-restart", "ai-goose.service"]]      # once for all
    user = yaml.safe_load(approvals.PERMISSIONS.read_text())["user"]
    assert user["always_allow"] == ["actions__restart_service"]
    assert user["never_allow"] == ["actions__connect_network"]
    tools = {t["name"]: t for t in call(capsys, "approvals")["tools"]}
    assert tools["actions__restart_service"]["choice"] == "allow"
    assert tools["actions__connect_network"]["choice"] == "never"
    log_admin.approve(["actions__restart_service=ask"], run)
    assert yaml.safe_load(approvals.PERMISSIONS.read_text())["user"]["always_allow"] == []

    before = approvals.PERMISSIONS.read_text()
    for bad in (["restart_service"], ["x=allow"], ["actions__restart_service=yes"], [],
                ["actions__rescan_wifi=allow", "nope=allow"]):
        with pytest.raises(approvals.ApprovalError):
            log_admin.approve(bad, run)
    assert approvals.PERMISSIONS.read_text() == before       # all or nothing


@pytest.mark.parametrize("argv", [[], ["approvals", "x"], ["diff"], ["undo", "a", "b"], ["rm", "x"]])
def test_nothing_else_is_offered(machine, capsys, argv):
    assert "error" in call(capsys, *argv)


def test_every_operation_has_its_own_action_and_only_reading_is_free():
    ops = {}
    for a in ET.parse(POLICY).getroot().iter("action"):
        notes = {n.get("key"): n.text for n in a.iter("annotate")}
        assert notes["org.freedesktop.policykit.exec.path"] == "/usr/libexec/ai-log-admin"
        assert a.find("defaults/allow_any").text == a.find("defaults/allow_inactive").text == "no"
        ops[notes["org.freedesktop.policykit.exec.argv1"]] = a.find("defaults/allow_active").text
    offered = set(re.findall(r'case \["(\w+)"', Path(log_admin.__file__).read_text()))
    assert set(ops) == offered
    assert ops.pop("approvals") == "yes"
    assert all(v.startswith("auth_admin") for v in ops.values())
