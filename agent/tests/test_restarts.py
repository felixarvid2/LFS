"""ai-restarts: processes that still run files an update replaced."""

import datetime as dt
import json
import os
from pathlib import Path

from ai_agent import health, restarts

NOW = dt.datetime(2026, 12, 11, 2, 0, tzinfo=dt.timezone.utc)


def fake_proc(root, pid, cgroup, maps="", exe="/usr/bin/true", comm="prog"):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "cgroup").write_text(f"0::{cgroup}\n")
    (d / "maps").write_text(maps)
    (d / "comm").write_text(comm + "\n")
    os.symlink(exe, d / "exe")


def maps_line(path, deleted=True):
    return (f"7f0000000000-7f0000001000 r-xp 00000000 00:1f 1234   {path}"
            + (" (deleted)" if deleted else "") + "\n")


def test_unit_of():
    assert restarts.unit_of("0::/init.scope\n") == ("init", "init.scope", None)
    assert restarts.unit_of("0::/system.slice/sshd.service") == ("system", "sshd.service", None)
    assert restarts.unit_of("0::/system.slice/system-getty.slice/getty@tty1.service") == \
        ("system", "getty@tty1.service", None)
    assert restarts.unit_of("0::/user.slice/user-1000.slice/session-3.scope") == \
        ("session", "session-3.scope", 1000)
    assert restarts.unit_of("0::/user.slice/user-1000.slice/user@1000.service/app.slice/"
                            "pipewire.service") == ("user", "pipewire.service", 1000)
    assert restarts.unit_of("0::/user.slice/user-1000.slice/user@1000.service/init.scope") == \
        ("user", "user@1000.service", 1000)
    assert restarts.unit_of("") == ("unknown", "", None)


def test_deleted_files(tmp_path):
    fake_proc(tmp_path, 1, "/init.scope", exe="/usr/bin/old (deleted)",
              maps=maps_line("/usr/lib/libcrypto.so.4")
              + maps_line("/usr/lib/libcrypto.so.4")
              + maps_line("/usr/lib/libz.so.1", deleted=False)
              + maps_line("/tmp/scratch")             # deleted on purpose
              + "7f0000000000-7f0000001000 rw-s 00000000 00:01 9  /memfd:x (deleted)\n")
    assert restarts.deleted_files(tmp_path / "1") == ["/usr/bin/old", "/usr/lib/libcrypto.so.4"]


def test_scan_and_advise(tmp_path):
    lib = maps_line("/usr/lib/libcrypto.so.4")
    fake_proc(tmp_path, 1, "/init.scope", maps=lib, comm="systemd")
    fake_proc(tmp_path, 400, "/system.slice/sshd.service", maps=lib, comm="sshd")
    fake_proc(tmp_path, 401, "/system.slice/sshd.service", maps=lib, comm="sshd")
    fake_proc(tmp_path, 500, "/system.slice/cups.service", maps=lib, comm="cupsd")
    fake_proc(tmp_path, 600, "/system.slice/dbus.service", maps=lib, comm="dbus-daemon")
    fake_proc(tmp_path, 700, "/user.slice/user-1000.slice/session-2.scope", maps=lib,
              comm="cosmic-session")
    fake_proc(tmp_path, 800, "/user.slice/user-1000.slice/user@1000.service/session.slice/"
              "pipewire.service", maps=lib, comm="pipewire")
    fake_proc(tmp_path, 900, "/system.slice/ok.service", maps=maps_line("/usr/lib/x", False))
    (tmp_path / "self").mkdir()      # not a pid
    entries = restarts.advise(restarts.scan(tmp_path),
                              may_restart=lambda unit: unit != "sshd.service")
    by_unit = {e["unit"]: e for e in entries}
    assert set(by_unit) == {"init.scope", "sshd.service", "cups.service", "dbus.service",
                            "session-2.scope", "pipewire.service"}
    assert sorted(by_unit["sshd.service"]["pids"]) == [400, 401]
    assert by_unit["sshd.service"]["programs"] == ["sshd"]
    assert {u: e["action"] for u, e in by_unit.items()} == {
        "init.scope": "reexec", "sshd.service": "sudo", "cups.service": "restart",
        "dbus.service": "reboot", "session-2.scope": "logout", "pipewire.service": "user"}
    assert by_unit["pipewire.service"]["uid"] == 1000


def test_the_agent_policy_decides(tmp_path, monkeypatch):
    from ai_agent import mcp_actions
    monkeypatch.setattr(mcp_actions, "RULES", tmp_path / "missing.rules")
    assert restarts._agent_may_restart("cups.service") is False
    rules = Path(__file__).parents[2] / "system/polkit/50-ai-actions.rules"
    monkeypatch.setattr(mcp_actions, "RULES", rules)
    assert restarts._agent_may_restart("cups.service") is True
    assert restarts._agent_may_restart("sshd.service") is False
    assert restarts._agent_may_restart("systemd-networkd.service") is True


def test_save_load_and_text(tmp_path, monkeypatch):
    path = tmp_path / "r" / "report.json"
    monkeypatch.setenv("AI_RESTARTS_REPORT", str(path))
    data = {"checked": NOW.isoformat(), "complete": True,
            "units": [{"unit": "cups.service", "kind": "system", "uid": None, "pids": [5],
                       "programs": ["cupsd"], "files": ["/usr/lib/libcrypto.so.4"],
                       "action": "restart"}]}
    restarts.save(data)
    assert oct(path.stat().st_mode & 0o777) == "0o644"
    assert restarts.load() == data
    out = restarts.text(data)
    assert "cupsd uses /usr/lib/libcrypto.so.4" in out
    assert "sudo systemctl restart cups.service" in out
    assert "Nothing runs replaced files" in restarts.text(dict(data, units=[]))
    assert "not root" in restarts.text(dict(data, units=[], complete=False))


def test_cli_runs_here(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("AI_RESTARTS_REPORT", str(tmp_path / "report.json"))
    assert restarts.main(["--json"]) == 0
    assert "units" in json.loads(capsys.readouterr().out)
    assert restarts.main(["--save"]) == 0
    assert restarts.load()["units"] is not None


def entry(unit, action, kind="system", programs=("p",)):
    return {"unit": unit, "kind": kind, "uid": None, "pids": [1], "programs": list(programs),
            "files": ["/usr/lib/libssl.so.4"], "action": action}


def test_health_finding_for_services(tmp_path):
    path = tmp_path / "report.json"
    restarts.save({"checked": NOW.isoformat(), "complete": True,
                   "units": [entry("cups.service", "restart"), entry("sshd.service", "sudo")]},
                  path)
    [f] = health.restarts(path, NOW)
    assert f["id"] == "restart:cups.service,sshd.service"
    assert f["severity"] == "warning"
    assert f["title"] == "2 services still run replaced files"
    assert "Only you may restart sshd.service" in f["detail"]
    assert "Should I restart cups.service?" in f["ask"]


def test_health_finding_for_the_session(tmp_path):
    path = tmp_path / "report.json"
    restarts.save({"checked": NOW.isoformat(), "complete": True,
                   "units": [entry("session-2.scope", "logout", "session", ["cosmic-panel"])]},
                  path)
    [f] = health.restarts(path, NOW)
    assert (f["severity"], f["title"]) == ("info", "Log out and in to finish the update")
    restarts.save({"checked": NOW.isoformat(), "complete": True,
                   "units": [entry("session-2.scope", "logout", "session"),
                             entry("dbus.service", "reboot")]}, path)
    [f] = health.restarts(path, NOW)
    assert f["severity"] == "warning"
    assert f["id"] == "restart-session:dbus.service,session-2.scope"
    assert "restart the computer" in f["detail"]


def test_health_ignores_a_stale_or_missing_report(tmp_path):
    path = tmp_path / "report.json"
    assert health.restarts(path, NOW) == []
    restarts.save({"checked": (NOW - dt.timedelta(hours=5)).isoformat(), "complete": True,
                   "units": [entry("cups.service", "restart")]}, path)
    assert health.restarts(path, NOW) == []
    restarts.save({"checked": NOW.isoformat(), "complete": True, "units": []}, path)
    assert health.restarts(path, NOW) == []
