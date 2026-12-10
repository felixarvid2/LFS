"""Changes to files in /etc and package installs: the polkit rule, the
library (changes.py), the root helper (changesd.py) and the MCP server
(mcp_changes.py). The helper runs against a directory standing in for /,
except in the `volume` test, which takes a real btrfs snapshot."""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import threading
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ai_agent import changes, changesd, mcp_changes, snapshot
from test_snapshot import volume  # noqa: F401  (fixture)

RULES = Path(__file__).resolve().parents[2] / "system/polkit/50-ai-changes.rules"
POLICY = changes.Policy.load(RULES)

PATHS = [
    "/etc/systemd/logind.conf.d/50-ai.conf", "/etc/systemd/journald.conf.d/size.conf",
    "/etc/systemd/resolved.conf.d/dns.conf", "/etc/NetworkManager/conf.d/wifi.conf",
    "/etc/bluetooth/main.conf", "/etc/xdg/mimeapps.list", "/etc/locale.conf",
    "/etc/systemd/logind.conf", "/etc/systemd/system.conf", "/etc/systemd/logind.conf.d/x.txt",
    "/etc/systemd/logind.conf.d/sub/x.conf", "/etc/NetworkManager/conf.d/a/b.conf",
    "/etc/systemd/system/x.service.d/override.conf", "/etc/systemd/user/a.service",
    "/etc/ai/agent.toml", "/etc/polkit-1/rules.d/99.rules", "/etc/sudoers",
    "/etc/sudoers.d/ai", "/etc/pam.d/login", "/etc/shadow", "/etc/passwd-",
    "/etc/udev/rules.d/99.rules", "/etc/modprobe.d/x.conf", "/etc/sysctl.d/x.conf",
    "/etc/profile.d/x.sh", "/etc/ld.so.preload", "/etc/fstab", "/etc/default/grub",
    "/etc/xdg/autostart/x.desktop", "/etc/NetworkManager/system-connections/home.nmconnection",
    "/etc/hosts", "/etc/../etc/bluetooth/main.conf", "/etc/bluetooth/./main.conf",
    "/etc//bluetooth/main.conf", "/etc/bluetooth/main.conf/", "etc/bluetooth/main.conf",
    "/etc/bluetooth/main conf", "/home/u/.bashrc", "/etc",
]
PACKAGES = ["kladd", "cosmic-term", "linux", "linux-firmware", "nvidia-open", "nvidia-utils",
            "goose", "gtk+3", "-x", "Kladd", "a/b", "", "x" * 70]


# -- the rule ----------------------------------------------------------------

def test_policy_decisions():
    assert POLICY.may_write("/etc/systemd/logind.conf.d/50-ai.conf")
    assert POLICY.may_write("/etc/bluetooth/main.conf")
    assert not POLICY.may_write("/etc/systemd/logind.conf")
    assert not POLICY.may_write("/etc/systemd/logind.conf.d/sub/x.conf")
    assert not POLICY.may_write("/etc/ai/agent.toml")
    assert not POLICY.may_write("/etc/../etc/bluetooth/main.conf")
    assert POLICY.may_install("kladd") and POLICY.may_install("gtk+3")
    assert not POLICY.may_install("linux") and not POLICY.may_install("goose")


def test_hard_protection_wins_over_the_rule():
    p = changes.Policy(["/etc/**"], [], [])
    assert p.may_write("/etc/hosts")
    for path in ("/etc/ai/agent.toml", "/etc/sudoers", "/etc/pam.d/su",
                 "/etc/systemd/system/a.service", "/etc/polkit-1/rules.d/x.rules"):
        assert not p.may_write(path), path


def test_path_patterns():
    assert changes.path_matches("/etc/a/*.conf", "/etc/a/b.conf")
    assert not changes.path_matches("/etc/a/*.conf", "/etc/a/b/c.conf")
    assert changes.path_matches("/etc/a/**", "/etc/a/b/c.conf")
    assert changes.path_matches("/etc/passwd*", "/etc/passwd-")
    assert not changes.path_matches("/etc/a.conf", "/etc/aXconf")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the rule")
def test_rule_and_python_agree(tmp_path):
    script = tmp_path / "run.js"
    script.write_text("""
var fs = require('fs');
var rules = [];
var polkit = {Result: {YES: 'yes', NO: 'no', NOT_HANDLED: null},
              addRule: function (f) { rules.push(f); }};
eval(fs.readFileSync(process.argv[2], 'utf8'));
var input = JSON.parse(process.argv[3]);
function ask(id, user, details) {
    return rules[0]({id: id, lookup: function (k) { return details[k]; }}, {user: user});
}
var out = {paths: {}, packages: {}, other: []};
input.paths.forEach(function (p) {
    out.paths[p] = ask('lfs.ainative.changes.edit-file', 'ai', {path: p});
});
input.packages.forEach(function (p) {
    out.packages[p] = ask('lfs.ainative.changes.install-package', 'ai', {package: p});
});
out.other.push(ask('lfs.ainative.changes.edit-file', 'felix', {path: '/etc/bluetooth/main.conf'}));
out.other.push(ask('lfs.ainative.changes.install-package', 'felix', {package: 'kladd'}));
out.other.push(ask('org.freedesktop.systemd1.manage-units', 'ai', {}));
out.other.push(ask('lfs.ainative.changes.edit-file', 'ai', {}));
console.log(JSON.stringify(out));
""")
    proc = subprocess.run(["node", str(script), str(RULES),
                           json.dumps({"paths": PATHS, "packages": PACKAGES})],
                          capture_output=True, text=True, check=True)
    out = json.loads(proc.stdout)
    for p in PATHS:
        assert out["paths"][p] == ("yes" if POLICY.may_write(p) else "no"), p
    for p in PACKAGES:
        assert out["packages"][p] == ("yes" if POLICY.may_install(p) else "no"), p
    # Other users and other actions are left to the defaults (auth_admin).
    assert out["other"] == [None, None, None, "no"]


def test_installed_copies_are_the_same_rule():
    text = (Path(__file__).resolve().parents[2] / "system/install-agent.sh").read_text()
    assert "/etc/polkit-1/rules.d/50-ai-changes.rules" in text
    assert "/usr/share/ai/50-ai-changes.rules" in text


# -- files -------------------------------------------------------------------

@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "etc/bluetooth").mkdir(parents=True)
    (r / "etc/bluetooth/main.conf").write_text("[General]\n#AutoEnable=true\nName=legion\n")
    os.chmod(r / "etc/bluetooth/main.conf", 0o640)
    (r / "etc/systemd").mkdir()
    return r


def test_check_target(root, tmp_path):
    st = changes.check_target("/etc/bluetooth/main.conf", root, must_exist=True)
    assert st.st_size > 0
    assert changes.check_target("/etc/systemd/logind.conf.d/a.conf", root) is None
    with pytest.raises(changes.ChangeError, match="exists already"):
        changes.check_target("/etc/bluetooth/main.conf", root, must_exist=False)
    with pytest.raises(changes.ChangeError, match="does not exist"):
        changes.check_target("/etc/bluetooth/input.conf", root, must_exist=True)
    (tmp_path / "elsewhere").mkdir()
    (root / "etc/NetworkManager").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(changes.ChangeError, match="symbolic link"):
        changes.check_target("/etc/NetworkManager/conf.d/a.conf", root)
    (root / "etc/locale.conf").symlink_to(root / "etc/bluetooth/main.conf")
    with pytest.raises(changes.ChangeError, match="symbolic link"):
        changes.check_target("/etc/locale.conf", root)
    (root / "etc/vconsole.conf").mkdir()
    with pytest.raises(changes.ChangeError, match="not a regular file"):
        changes.check_target("/etc/vconsole.conf", root)
    (root / "etc/big.conf").write_bytes(b"x" * (changes.MAX_FILE + 1))
    with pytest.raises(changes.ChangeError, match="larger"):
        changes.check_target("/etc/big.conf", root)


def test_apply_edit():
    text = "a=1\nb=2\nb=2\n"
    assert changes.apply_edit(text, "a=1\n", "a=3\n") == "a=3\nb=2\nb=2\n"
    with pytest.raises(changes.ChangeError, match="occurs 2 times"):
        changes.apply_edit(text, "b=2", "b=3")
    with pytest.raises(changes.ChangeError, match="does not occur"):
        changes.apply_edit(text, "c=1", "c=2")
    with pytest.raises(changes.ChangeError, match="empty"):
        changes.apply_edit(text, "", "x")
    with pytest.raises(changes.ChangeError, match="REDACTED"):
        changes.apply_edit("psk=secret\n", "psk=[REDACTED]", "psk=x")


def test_write_keeps_owner_and_mode(root):
    path = "/etc/bluetooth/main.conf"
    st = changes.check_target(path, root)
    changes.write_file(path, "new\n", root, changes.owner_of(st))
    after = os.stat(root / path.lstrip("/"))
    assert (after.st_mode & 0o777) == 0o640 and after.st_uid == st.st_uid
    changes.write_file("/etc/systemd/logind.conf.d/a.conf", "x\n", root)
    assert (os.stat(root / "etc/systemd/logind.conf.d/a.conf").st_mode & 0o777) == 0o644
    assert not [p for p in (root / "etc/bluetooth").iterdir() if p.name.startswith(".")]


def test_record_list_undo_and_prune(root, tmp_path):
    store = tmp_path / "store"
    path = "/etc/bluetooth/main.conf"
    before = changes.read_text(path, root)
    st = changes.check_target(path, root)
    after = before.replace("#AutoEnable=true", "AutoEnable=true")
    changes.write_file(path, after, root, changes.owner_of(st))
    info = changes.record(path, before, after, "turn on at boot", st, "agent", "snap-1",
                          store=store)
    assert changes.list_changes(store)[0]["id"] == info["id"]
    assert "+AutoEnable=true" in (store / info["id"] / "diff").read_text()
    assert (os.stat(store / info["id"] / "before").st_mode & 0o777) == 0o600
    plan, text = changes.undo_plan(info["id"], root, store)
    assert text == before
    changes.apply_undo(plan, text, root)
    assert changes.read_text(path, root) == before
    # Changed since: refused.
    (root / path.lstrip("/")).write_text("someone else\n")
    with pytest.raises(changes.ChangeError, match="has changed since"):
        changes.undo_plan(info["id"], root, store)
    with pytest.raises(changes.ChangeError, match="invalid change id"):
        changes.get("../x", store)
    for i in range(5):
        changes.record(f"/etc/x{i}.conf", None, "x\n", "r", None, "agent", None, store=store)
    changes.prune(store, keep=3)
    assert len(changes.list_changes(store)) == 3


def test_ai_changes_cli_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(changes, "STORE", tmp_path)
    assert changes.main([]) == 0
    assert "no changes" in capsys.readouterr().out
    changes.record("/etc/locale.conf", None, "LANG=sv_SE.UTF-8\n", "Swedish", None, "agent",
                   "20261210-120000", store=tmp_path)
    assert changes.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "created" in out and "/etc/locale.conf" in out and "Swedish" in out


# -- the helper ----------------------------------------------------------------

class FakeContext(changesd.Context):
    def __init__(self, root, store, config, snap="20261210-120000", allow=True):
        super().__init__()
        self.root, self.store, self.rules = root, store, RULES
        self.asked, self.ran, self._snap, self._allow = [], [], snap, allow
        self.auth = self._auth
        self.run = self._run
        os.environ["AI_AGENT_CONFIG"] = str(config)

    def _auth(self, action, pid, uid, details=None):
        self.asked.append((action, details))
        return self._allow

    def _run(self, argv, **kw):
        self.ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def snapshot(self, description):
        if self._snap == "fail":
            return super().snapshot(description)
        return self._snap


@pytest.fixture
def ctx(root, tmp_path, monkeypatch):
    config = tmp_path / "agent.toml"
    recipes = tmp_path / "recipes"
    (recipes / "kladd").mkdir(parents=True)
    (recipes / "kladd/recipe.toml").write_text("[package]\n")
    config.write_text(f'[changes]\nrecipes = "{recipes}"\nlpkg = "/usr/bin/lpkg"\n')
    monkeypatch.setenv("AI_AGENT_CONFIG", str(config))
    return FakeContext(root, tmp_path / "store", config)


def test_helper_edit(ctx, root):
    reply = changesd.handle({"op": "edit", "path": "/etc/bluetooth/main.conf",
                             "old": "#AutoEnable=true\n", "new": "AutoEnable=true\n",
                             "reason": "bluetooth on at boot"}, 1, 2, ctx)
    assert "error" not in reply, reply
    assert reply["change"]["snapshot"] == "20261210-120000"
    assert "+AutoEnable=true" in reply["diff"]
    assert "AutoEnable=true\nName" in (root / "etc/bluetooth/main.conf").read_text()
    assert ctx.asked == [(changesd.ACTION_EDIT, {"path": "/etc/bluetooth/main.conf"})]


def test_helper_create_then_undo(ctx, root):
    path = "/etc/systemd/logind.conf.d/50-ai.conf"
    reply = changesd.handle({"op": "create", "path": path, "content": "[Login]\nHandleLidSwitch=ignore\n",
                             "reason": "lid"}, 1, 2, ctx)
    assert reply["change"]["created"] is True, reply
    assert (root / path.lstrip("/")).read_text().startswith("[Login]")
    again = changesd.handle({"op": "create", "path": path, "content": "x", "reason": "r"}, 1, 2, ctx)
    assert "exists already" in again["error"]
    undo = changesd.handle({"op": "undo", "id": reply["change"]["id"], "reason": "not wanted"},
                           1, 2, ctx)
    assert undo["change"]["removed"] is True and undo["change"]["undoes"] == reply["change"]["id"]
    assert not (root / path.lstrip("/")).exists()


@pytest.mark.parametrize("req, error", [
    ({"op": "edit", "path": "/etc/ai/agent.toml", "old": "a", "new": "b", "reason": "r"},
     "not one of the files"),
    ({"op": "edit", "path": "/etc/../etc/bluetooth/main.conf", "old": "a", "new": "b",
      "reason": "r"}, "not a path under /etc"),
    ({"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "Name=legion", "new": "Name=x"},
     "give a reason"),
    ({"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "nope", "new": "x", "reason": "r"},
     "does not occur"),
    ({"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "Name=legion", "new": "Name=legion",
      "reason": "r"}, "same as the old"),
    ({"op": "create", "path": "/etc/locale.conf", "content": "key=[REDACTED]", "reason": "r"},
     "REDACTED"),
    ({"op": "delete", "path": "/etc/locale.conf"}, "unsupported operation"),
    ({"op": "undo", "id": "20991231-000000", "reason": "r"}, "no change"),
    ({"op": "install", "package": "linux", "reason": "r"}, "may not be installed"),
    ({"op": "install", "package": "cosmic-term", "reason": "r"}, "no recipe"),
    ({"op": "install", "package": "../x", "reason": "r"}, "not a package name"),
])
def test_helper_refuses(ctx, root, req, error):
    reply = changesd.handle(req, 1, 2, ctx)
    assert error in reply.get("error", ""), reply
    assert (root / "etc/bluetooth/main.conf").read_text().endswith("Name=legion\n")


def test_helper_needs_polkit(ctx, root):
    ctx._allow = False
    reply = changesd.handle({"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "legion",
                             "new": "x", "reason": "r"}, 1, 2, ctx)
    assert "not authorized by polkit" in reply["error"]
    assert "legion" in (root / "etc/bluetooth/main.conf").read_text()


def test_helper_never_read(ctx, root, tmp_path):
    (tmp_path / "agent.toml").write_text('[privacy]\nnever_read = ["/etc/bluetooth"]\n')
    reply = changesd.handle({"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "legion",
                             "new": "x", "reason": "r"}, 1, 2, ctx)
    assert "never_read" in reply["error"]


def test_helper_without_snapshot(ctx, root, tmp_path):
    """No btrfs here: refused by default, allowed with require_snapshot = false."""
    ctx._snap = "fail"
    req = {"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "legion", "new": "x",
           "reason": "r"}
    reply = changesd.handle(req, 1, 2, ctx)
    assert "no snapshot could be taken first" in reply["error"]
    assert "legion" in (root / "etc/bluetooth/main.conf").read_text()
    (tmp_path / "agent.toml").write_text("[changes]\nrequire_snapshot = false\n")
    reply = changesd.handle(req, 1, 2, ctx)
    assert reply["change"]["snapshot"] is None


def test_helper_install(ctx, tmp_path):
    (tmp_path / "agent.toml").write_text(
        f'[changes]\nrequire_snapshot = false\nrecipes = "{tmp_path / "recipes"}"\n')
    reply = changesd.handle({"op": "install", "package": "kladd", "reason": "the user asked"},
                            1, 2, ctx)
    assert reply["job"].startswith("ai-lpkg-kladd-") and reply["job"].endswith(".service"), reply
    assert ctx.asked == [(changesd.ACTION_INSTALL, {"package": "kladd"})]
    run = ctx.ran[-1]
    assert run[0] == "systemd-run" and run[-3:] == ["/usr/bin/lpkg", "install", "kladd"]
    assert f"--setenv=LPKG_RECIPES={tmp_path / 'recipes'}" in run
    assert "--setenv=HOME=/root" in run
    # Already one running: refused.
    ctx._run = lambda argv, **kw: subprocess.CompletedProcess(
        argv, 0, "ai-lpkg-x-20261210-120000.service loaded active running lpkg\n", "")
    ctx.run = ctx._run
    reply = changesd.handle({"op": "install", "package": "kladd", "reason": "r"}, 1, 2, ctx)
    assert "already running" in reply["error"]


def test_helper_install_needs_snapshot_layout(ctx):
    reply = changesd.handle({"op": "install", "package": "kladd", "reason": "r"}, 1, 2, ctx)
    assert "could not take a snapshot first" in reply["error"]


def test_unit_names():
    assert changesd.unit_name("gtk+3", "20261210-120000") == "ai-lpkg-gtk_3-20261210-120000.service"
    assert mcp_changes.JOB_RE.match(changesd.unit_name("kladd", "20261210-120000"))


def test_helper_real_snapshot(volume, tmp_path):  # noqa: F811
    """The whole edit on a real btrfs volume: a snapshot first, holding the old file."""
    root = volume["root"]
    (root / "etc/bluetooth").mkdir()
    (root / "etc/bluetooth/main.conf").write_text("[General]\n#AutoEnable=true\n")
    config = tmp_path / "agent.toml"
    config.write_text("")
    ctx = FakeContext(root, tmp_path / "store", config, snap=None)
    ctx.snapdir = volume["snapdir"]
    ctx.snapshot = changesd.Context.snapshot.__get__(ctx)
    req = {"op": "edit", "path": "/etc/bluetooth/main.conf", "old": "#AutoEnable", "new":
           "AutoEnable", "reason": "on at boot"}
    first = changesd.handle(req, 1, 2, ctx)
    assert first["change"]["snapshot"], first
    snap = snapshot.get(first["change"]["snapshot"], volume["snapdir"])
    assert snap["created_by"] == "agent"
    assert "#AutoEnable" in Path(snap["path"], "etc/bluetooth/main.conf").read_text()
    # A second change within the minute shares the snapshot.
    second = changesd.handle({**req, "old": "AutoEnable=true", "new": "AutoEnable=false"}, 1, 2, ctx)
    assert second["change"]["snapshot"] == first["change"]["snapshot"]


def test_helper_protocol_over_a_socket():
    a, b = socket.socketpair()
    seen = {}

    def handler(req, pid, uid):
        seen.update(req=req, pid=pid)
        return {"error": "nope"}

    t = threading.Thread(target=changesd.serve, args=(b, handler))
    t.start()
    a.sendall(b'{"op": "edit", "path": "/etc/locale.conf"}\n')
    assert json.loads(a.makefile("rb").readline()) == {"error": "nope"}
    t.join()
    assert seen["pid"] == os.getpid() and seen["req"]["path"] == "/etc/locale.conf"


# -- the MCP server -----------------------------------------------------------

@pytest.fixture
def server_env(root, tmp_path, monkeypatch):
    config = tmp_path / "agent.toml"
    config.write_text('[privacy]\nnever_read = ["/etc/shadow"]\n')
    monkeypatch.setenv("AI_AGENT_CONFIG", str(config))
    monkeypatch.setattr(changes, "RULES_COPY", RULES)
    monkeypatch.setattr(changes, "ROOT", root)
    monkeypatch.setattr(changes, "STORE", tmp_path / "store")
    return root


def test_read_config(server_env):
    root = server_env
    (root / "etc/bluetooth/main.conf").write_text("[General]\npassword=hunter2\n")
    out = mcp_changes.read_config("/etc/bluetooth/main.conf")
    assert out["writable"] is True and "hunter2" not in out["text"]
    assert mcp_changes.read_config("/etc/locale.conf") == {
        "path": "/etc/locale.conf", "exists": False, "writable": True}
    with pytest.raises(ToolError, match="never read"):
        mcp_changes.read_config("/etc/shadow")
    with pytest.raises(ToolError, match="normalized"):
        mcp_changes.read_config("/var/lib/ai/x")


def test_edit_config_checks_before_asking(server_env, monkeypatch):
    monkeypatch.setattr(changesd, "request", lambda *a: pytest.fail("helper asked"))
    with pytest.raises(ToolError, match="not one of the files"):
        mcp_changes.edit_config("/etc/sudoers", "a", "b", "r")
    with pytest.raises(ToolError, match="REDACTED"):
        mcp_changes.edit_config("/etc/bluetooth/main.conf", "psk=[REDACTED]", "x", "r")
    with pytest.raises(ToolError, match="give a reason"):
        mcp_changes.edit_config("/etc/bluetooth/main.conf", "a", "b", " ")
    with pytest.raises(ToolError, match="may not be installed"):
        mcp_changes.install_package("goose", "upgrade")


def test_edit_config_through_the_helper(server_env, tmp_path, monkeypatch):
    """The MCP tool, a real Unix socket and the helper with a fake context."""
    root = server_env
    path = str(tmp_path / "changes.sock")
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen()
    ctx = FakeContext(root, tmp_path / "store", tmp_path / "agent.toml")

    def accept():
        conn, _ = srv.accept()
        with conn:
            changesd.serve(conn, lambda req, pid, uid: changesd.handle(req, pid, uid, ctx))

    t = threading.Thread(target=accept)
    t.start()
    monkeypatch.setattr(mcp_changes, "SOCKET", path)
    out = mcp_changes.edit_config("/etc/bluetooth/main.conf", "Name=legion", "Name=laptop",
                                  "the user wants another name")
    t.join()
    srv.close()
    assert out["path"] == "/etc/bluetooth/main.conf" and "+Name=laptop" in out["diff"]
    assert mcp_changes.list_changes()[-1]["id"] == out["id"]


def test_without_helper(server_env, tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_changes, "SOCKET", str(tmp_path / "none.sock"))
    with pytest.raises(ToolError, match="ai-changes.socket"):
        mcp_changes.create_config("/etc/locale.conf", "LANG=sv_SE.UTF-8\n", "Swedish")


def test_package_job(monkeypatch):
    calls = []

    def run(argv):
        calls.append(argv)
        if argv[1] == "show":
            return "LoadState=not-found\nActiveState=inactive\nResult=success\n"
        if argv[0] == "journalctl":
            return "lpkg: building kladd-2.21.0\nlpkg: kladd: installed 2.21.0\n"
        return "ai-lpkg-kladd-20261210-120000.service loaded failed failed lpkg\n"

    monkeypatch.setattr(mcp_changes, "_run", run)
    done = mcp_changes.package_job("ai-lpkg-kladd-20261210-120000.service")
    assert done["state"] == "finished" and done["log"][-1].endswith("installed 2.21.0")
    listed = mcp_changes.package_job()
    assert listed["jobs"][0]["active"] == "failed"
    with pytest.raises(ToolError, match="not a job"):
        mcp_changes.package_job("sshd.service")


def test_tools_and_annotations():
    tools = {t.name: t for t in asyncio.run(mcp_changes.server.list_tools())}
    assert set(tools) == {"read_config", "writable_files", "edit_config", "create_config",
                          "list_changes", "undo_change", "install_package", "package_job"}
    for name in ("read_config", "writable_files", "list_changes", "package_job"):
        assert tools[name].annotations.read_only_hint is True
    for name in ("edit_config", "create_config", "undo_change", "install_package"):
        assert tools[name].annotations.read_only_hint is False


@pytest.mark.skipif(os.geteuid() != 0, reason="ai-changes undo needs root")
def test_ai_changes_cli_undo(root, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(changes, "ROOT", root)
    monkeypatch.setattr(changes, "STORE", tmp_path / "store")
    path = "/etc/bluetooth/main.conf"
    before = changes.read_text(path, root)
    st = changes.check_target(path, root)
    changes.write_file(path, "changed\n", root, changes.owner_of(st))
    info = changes.record(path, before, "changed\n", "r", st, "agent", None,
                          store=tmp_path / "store")
    assert changes.main(["undo", info["id"]]) == 0
    assert changes.read_text(path, root) == before
    assert changes.list_changes(tmp_path / "store")[-1]["undoes"] == info["id"]
    assert changes.main(["undo", info["id"]]) == 1      # the file changed since
    assert "has changed since" in capsys.readouterr().err
