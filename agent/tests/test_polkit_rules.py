"""All the agent's polkit rules together, in the order polkit runs them."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SYSTEM = Path(__file__).resolve().parents[2] / "system"
RULES = sorted((SYSTEM / "polkit").glob("*.rules"), key=lambda p: p.name)

# (action, user, details, expected): "yes", "no" or None (polkit's defaults).
CASES = [
    # allowed by 50-ai-*.rules
    ("org.freedesktop.systemd1.manage-units", "ai", {"unit": "cups.service", "verb": "restart"}, "yes"),
    ("org.freedesktop.NetworkManager.network-control", "ai", {}, "yes"),
    ("org.freedesktop.NetworkManager.wifi.scan", "ai", {}, "yes"),
    ("org.freedesktop.UPower.PowerProfiles.switch-profile", "ai", {}, "yes"),
    ("lfs.ainative.snapshot.create", "ai", {}, "yes"),
    ("lfs.ainative.changes.edit-file", "ai", {"path": "/etc/locale.conf"}, "yes"),
    ("lfs.ainative.changes.install-package", "ai", {"package": "htop"}, "yes"),
    # refused by 50-ai-*.rules
    ("org.freedesktop.systemd1.manage-units", "ai", {"unit": "dbus.service", "verb": "restart"}, "no"),
    ("lfs.ainative.changes.edit-file", "ai", {"path": "/etc/sudoers"}, "no"),
    ("lfs.ainative.changes.install-package", "ai", {"package": "linux"}, "no"),
    # refused by 99-ai-deny.rules: nothing earlier handles them
    ("org.freedesktop.udisks2.filesystem-mount", "ai", {}, "no"),
    ("org.freedesktop.udisks2.encrypted-unlock", "ai", {}, "no"),
    ("org.freedesktop.login1.power-off", "ai", {}, "no"),
    ("org.freedesktop.login1.inhibit-block-sleep", "ai", {}, "no"),
    ("org.freedesktop.fwupd.update-internal", "ai", {}, "no"),
    ("org.bluez.Agent1", "ai", {}, "no"),
    ("org.freedesktop.Flatpak.app-install", "ai", {}, "no"),
    ("org.freedesktop.timedate1.set-time", "ai", {}, "no"),
    ("lfs.ainative.log.approvals", "ai", {}, "no"),
    ("lfs.ainative.log.approve", "ai", {}, "no"),
    ("lfs.ainative.log.undo", "ai", {}, "no"),
    # left to their defaults, for ai-flatpak-updates
    ("org.freedesktop.Flatpak.appstream-update", "ai", {}, None),
    ("org.freedesktop.Flatpak.metadata-update", "ai", {}, None),
    # other users: never touched by the agent's rules
    ("org.freedesktop.udisks2.filesystem-mount", "felix", {}, None),
    ("org.freedesktop.systemd1.manage-units", "felix", {"unit": "cups.service", "verb": "restart"}, None),
    ("lfs.ainative.snapshot.create", "felix", {}, None),
    ("lfs.ainative.changes.edit-file", "felix", {"path": "/etc/locale.conf"}, None),
    ("lfs.ainative.log.approve", "felix", {}, None),
    ("org.freedesktop.login1.power-off", "root", {}, None),
]


def test_deny_rule_runs_last():
    names = [p.name for p in RULES]
    assert names[-1] == "99-ai-deny.rules"
    assert all(n.startswith("50-ai-") for n in names[:-1])


def test_install_script_installs_every_rule():
    script = (SYSTEM / "install-agent.sh").read_text()
    for p in RULES:
        assert f'"$sys/polkit/{p.name}" /etc/polkit-1/rules.d/{p.name}' in script, p.name


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the rules")
def test_rules_in_order(tmp_path):
    """Load every rule file into one engine and ask it like polkit does: the
    first rule that returns something other than NOT_HANDLED decides."""
    script = tmp_path / "run.js"
    script.write_text("""
var fs = require('fs');
var rules = [];
globalThis.polkit = {Result: {YES: "yes", NO: "no", NOT_HANDLED: null},
              addRule: function (f) { rules.push(f); }};
var files = JSON.parse(process.argv[2]);
// polkit runs all files in one JavaScript context (the global scope here).
files.forEach(function (f) { (0, eval)(fs.readFileSync(f, 'utf8')); });
var cases = JSON.parse(process.argv[3]);
var out = cases.map(function (c) {
    var action = {id: c[0], lookup: function (k) { return c[2][k]; }};
    for (var i = 0; i < rules.length; i++) {
        var r = rules[i](action, {user: c[1]});
        if (r !== null && r !== undefined) { return r; }
    }
    return null;
});
console.log(JSON.stringify(out));
""")
    files = json.dumps([str(p) for p in RULES])
    cases = json.dumps([list(c[:3]) for c in CASES])
    proc = subprocess.run(["node", str(script), files, cases],
                          capture_output=True, text=True, check=True)
    for case, got in zip(CASES, json.loads(proc.stdout)):
        assert got == case[3], case
