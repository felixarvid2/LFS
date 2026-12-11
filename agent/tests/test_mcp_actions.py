"""The actions MCP server and its polkit rule."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ai_agent import mcp_actions as ma

RULES = Path(__file__).resolve().parents[2] / "system/polkit/50-ai-actions.rules"

NAMES = [
    "NetworkManager.service", "bluetooth.service", "cups.service", "foo@bar.service",
    "systemd-resolved.service", "systemd-timesyncd.service", "systemd-networkd.service",
    "systemd-journald.service", "systemd-logind.service", "systemd-udevd.service",
    "dbus.service", "dbus-broker.service", "polkit.service", "ai-goose.service",
    "ai-snapshot@1-2.service", "display-manager.service", "greetd.service",
    "cosmic-greeter.service", "getty@tty1.service", "user@1000.service", "sshd.service",
    "emergency.service", "NetworkManager", "foo.socket", "-x.service", "a b.service",
    "aiX.service", "xdbus.service",
]


@pytest.fixture
def policy(monkeypatch):
    monkeypatch.setattr(ma, "RULES", RULES)
    return ma.load_policy()


def test_policy_from_the_polkit_rule(policy):
    denied, allowed = policy
    assert "dbus.service" in denied and "systemd-resolved.service" in allowed
    assert ma.may_restart("NetworkManager.service", policy)
    assert ma.may_restart("systemd-resolved.service", policy)
    assert not ma.may_restart("systemd-logind.service", policy)
    assert not ma.may_restart("ai-goose.service", policy)
    assert not ma.may_restart("getty@tty1.service", policy)
    assert not ma.may_restart("foo.socket", policy)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the rule")
def test_rule_and_server_agree(policy, tmp_path):
    """Run the real rule file in node with a stand-in polkit object, for every
    name, and as the full rule for user ai and another user."""
    script = tmp_path / "run.js"
    script.write_text("""
var fs = require('fs');
var rules = [];
var polkit = {Result: {YES: 'yes', NO: 'no', NOT_HANDLED: null},
              addRule: function (f) { rules.push(f); }};
eval(fs.readFileSync(process.argv[2], 'utf8'));
var names = JSON.parse(process.argv[3]);
function ask(id, user, details) {
    var action = {id: id, lookup: function (k) { return details[k]; }};
    return rules[0](action, {user: user});
}
var out = {may: {}, rule: {}};
names.forEach(function (n) {
    out.may[n] = aiMayRestart(n);
    out.rule[n] = ask('org.freedesktop.systemd1.manage-units', 'ai', {unit: n, verb: 'restart'});
});
out.stop = ask('org.freedesktop.systemd1.manage-units', 'ai', {unit: 'cups.service', verb: 'stop'});
out.start = ask('org.freedesktop.systemd1.manage-units', 'ai', {unit: 'cups.service', verb: 'start'});
out.tryrestart = ask('org.freedesktop.systemd1.manage-units', 'ai', {unit: 'cups.service', verb: 'try-restart'});
out.enable = ask('org.freedesktop.systemd1.manage-unit-files', 'ai', {});
out.felix = ask('org.freedesktop.systemd1.manage-units', 'felix', {unit: 'cups.service', verb: 'restart'});
out.nmcontrol = ask('org.freedesktop.NetworkManager.network-control', 'ai', {});
out.nmscan = ask('org.freedesktop.NetworkManager.wifi.scan', 'ai', {});
out.nmmodify = ask('org.freedesktop.NetworkManager.settings.modify.system', 'ai', {});
out.nmoff = ask('org.freedesktop.NetworkManager.enable-disable-network', 'ai', {});
out.snapshot = ask('lfs.ainative.snapshot.create', 'ai', {});
out.ppdswitch = ask('org.freedesktop.UPower.PowerProfiles.switch-profile', 'ai', {});
out.ppdhold = ask('org.freedesktop.UPower.PowerProfiles.hold-profile', 'ai', {});
out.ppdfelix = ask('org.freedesktop.UPower.PowerProfiles.switch-profile', 'felix', {});
console.log(JSON.stringify(out));
""")
    proc = subprocess.run(["node", str(script), str(RULES), json.dumps(NAMES)],
                          capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    for name in NAMES:
        assert out["may"][name] == ma.may_restart(name, policy), name
        assert out["rule"][name] == ("yes" if ma.may_restart(name, policy) else "no"), name
    assert (out["stop"], out["start"], out["tryrestart"]) == ("no", "no", "yes")
    assert out["enable"] == "no"
    assert out["felix"] is None                 # other users: polkit's defaults
    assert (out["nmcontrol"], out["nmscan"]) == ("yes", "yes")
    assert (out["nmmodify"], out["nmoff"]) == ("no", "no")
    assert out["snapshot"] is None              # left to 50-ai-snapshot.rules
    assert (out["ppdswitch"], out["ppdhold"], out["ppdfelix"]) == ("yes", "no", None)


class Fake:
    """Canned results for systemctl and nmcli, keyed by a part of the command."""

    def __init__(self):
        self.calls, self.results = [], []

    def add(self, key, stdout="", rc=0, stderr=""):
        self.results.append((key, subprocess.CompletedProcess([], rc, stdout, stderr)))

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        joined = " ".join(argv)
        for i, (key, res) in enumerate(self.results):
            if key in joined:
                return res
        raise AssertionError(f"unexpected command: {joined}")


@pytest.fixture
def fake(monkeypatch, policy):
    f = Fake()
    monkeypatch.setattr(ma, "_run", f)
    return f


SHOW_OK = "Id=cups.service\nLoadState=loaded\nActiveState=active\nSubState=running\nResult=success\n"


def test_restart_service(fake):
    fake.add("show", SHOW_OK)
    fake.add("restart", "")
    out = ma.restart_service("cups.service", "printer queue stuck")
    assert out == {"unit": "cups.service", "active_state": "active",
                   "sub_state": "running", "result": "success"}
    assert ["systemctl", "restart", "--no-ask-password", "--", "cups.service"] in fake.calls


def test_restart_refuses_denied_units_and_aliases(fake):
    with pytest.raises(ToolError, match="may not be restarted.*sudo systemctl restart dbus"):
        ma.restart_service("dbus.service", "x")
    assert fake.calls == []            # refused by name before asking systemd
    # An alias that is fine by name but points at a denied unit.
    fake.add("show", "Id=cosmic-greeter.service\nLoadState=loaded\n")
    with pytest.raises(ToolError, match="cosmic-greeter.service may not be restarted"):
        ma.restart_service("login-screen.service", "x")
    assert not any("restart" in c for c in fake.calls)


def test_restart_checks_name_reason_and_load_state(fake):
    with pytest.raises(ToolError, match="must end in .service"):
        ma.restart_service("cups.socket", "x")
    with pytest.raises(ToolError, match="give a reason"):
        ma.restart_service("cups.service", "   ")
    fake.add("show", "Id=nope.service\nLoadState=not-found\n")
    with pytest.raises(ToolError, match="not loaded"):
        ma.restart_service("nope.service", "x")


def test_restart_reports_polkit_refusal(fake):
    fake.add("show", SHOW_OK)
    fake.add("restart", rc=1, stderr="Failed to restart cups.service: Access denied")
    with pytest.raises(ToolError, match="polkit refused"):
        ma.restart_service("cups.service", "x")


CONNS = "Hemma\\: 5G:802-11-wireless:wlp4s0\nJobbet:802-11-wireless:\nVPN:vpn:\n"


def test_connect_and_disconnect_only_saved(fake):
    fake.add("connection show", CONNS)
    fake.add("connection up", "")
    fake.add("connection down", "")
    out = ma.connect_network("Hemma: 5G", "user asked")
    assert out == {"connection": "Hemma: 5G", "device": "wlp4s0", "active": True}
    assert ["nmcli", "--wait", "40", "connection", "up", "id", "Hemma: 5G"] in fake.calls
    with pytest.raises(ToolError, match="no saved connection"):
        ma.connect_network("Grannen", "x")
    with pytest.raises(ToolError, match="invalid connection name"):
        ma.connect_network("--help", "x")
    assert ma.disconnect_network("VPN", "x")["note"] == "it was not active"
    assert ma.disconnect_network("Hemma: 5G", "x") == {"connection": "Hemma: 5G", "active": False}


def test_rescan(fake):
    fake.add("rescan", "")
    assert ma.rescan_wifi() == {"scan": "requested"}


PPD_PROFILES = json.dumps({"type": "aa{sv}", "data": [
    {"Profile": {"type": "s", "data": "power-saver"}, "Driver": {"type": "s", "data": "platform_profile"}},
    {"Profile": {"type": "s", "data": "balanced"}, "Driver": {"type": "s", "data": "platform_profile"}},
    {"Profile": {"type": "s", "data": "performance"}, "Driver": {"type": "s", "data": "platform_profile"}}]})


def test_set_power_profile(fake):
    fake.add("get-property org.freedesktop.UPower.PowerProfiles /org/freedesktop/UPower/PowerProfiles "
             "org.freedesktop.UPower.PowerProfiles Profiles", PPD_PROFILES)
    fake.add("set-property", "")
    fake.add("ActiveProfile", json.dumps({"type": "s", "data": "power-saver"}))
    out = ma.set_power_profile("power-saver", "user is on battery")
    assert out == {"active_profile": "power-saver",
                   "available": ["power-saver", "balanced", "performance"]}
    assert ["busctl", "--system", "--allow-interactive-authorization=no", "set-property",
            *ma.PPD, "ActiveProfile", "s", "power-saver"] in fake.calls
    with pytest.raises(ToolError, match="unknown profile 'turbo'"):
        ma.set_power_profile("turbo", "x")


def test_set_power_profile_not_available_or_no_daemon(fake):
    fake.add("Profiles", json.dumps({"type": "aa{sv}", "data": [
        {"Profile": {"type": "s", "data": "power-saver"}},
        {"Profile": {"type": "s", "data": "balanced"}}]}))
    with pytest.raises(ToolError, match="performance is not available.*power-saver, balanced"):
        ma.set_power_profile("performance", "x")
    assert not any("set-property" in c for c in fake.calls)
    fake.results.clear()
    fake.add("Profiles", rc=1, stderr="Failed to get property: The name is not activatable")
    with pytest.raises(ToolError, match="power-profiles-daemon did not answer"):
        ma.set_power_profile("balanced", "x")


def test_missing_rule_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(ma, "RULES", tmp_path / "nope.rules")
    with pytest.raises(ToolError, match="cannot read"):
        ma.restart_service("cups.service", "x")


def test_tools_and_annotations():
    tools = {t.name: t for t in asyncio.run(ma.server.list_tools())}
    assert set(tools) == {"restart_service", "connect_network", "disconnect_network",
                          "rescan_wifi", "set_power_profile"}
    for name in ("restart_service", "connect_network", "disconnect_network", "set_power_profile"):
        assert tools[name].annotations.read_only_hint is False
    assert tools["rescan_wifi"].annotations.read_only_hint is True
