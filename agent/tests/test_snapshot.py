"""Snapshots: the library, the root helper's protocol and polkit check, the
MCP server and the CLI.

The `volume` tests use a real btrfs file system on a loop device laid out
like the laptop (@ as the root, @snapshots mounted at <root>/.snapshots).
They need root, btrfs-progs and loop devices, and are skipped otherwise.
"""

import json
import os
import shutil
import socket
import stat
import subprocess
import threading
from pathlib import Path

import pytest

from ai_agent import mcp_snapshot, snapshot, snapshotd


def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True)


@pytest.fixture
def volume(tmp_path):
    if os.geteuid() != 0 or not shutil.which("mkfs.btrfs"):
        pytest.skip("needs root and btrfs-progs")
    img = tmp_path / "vol.img"
    with open(img, "wb") as f:
        f.truncate(256 * 1024 * 1024)
    try:
        loop = subprocess.run(["losetup", "-f", "--show", str(img)], check=True,
                              capture_output=True, text=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        pytest.skip("no loop devices")
    top, root = tmp_path / "top", tmp_path / "root"
    top.mkdir()
    root.mkdir()
    try:
        _run("mkfs.btrfs", "-q", "-f", loop)
        _run("mount", loop, str(top))
        for sv in ("@", "@home", "@snapshots"):
            _run("btrfs", "subvolume", "create", str(top / sv))
        _run("umount", str(top))
        _run("mount", "-o", "subvol=@", loop, str(root))
        (root / ".snapshots").mkdir()
        _run("mount", "-o", "subvol=@snapshots", loop, str(root / ".snapshots"))
        etc = root / "etc"
        (etc / "ssh").mkdir(parents=True)
        (etc / "hostname").write_text("legion\n")
        (etc / "fstab").write_text("# fstab\n")
        (etc / "ssh/ssh_host_key").write_text("PRIVATE\n")
        yield {"loop": loop, "root": root, "snapdir": root / ".snapshots", "top": top}
    finally:
        subprocess.run(["umount", "-R", str(root)], capture_output=True)
        subprocess.run(["umount", str(top)], capture_output=True)
        subprocess.run(["losetup", "-d", loop], capture_output=True)


def create(v, description="test", by="felix"):
    return snapshot.create(description, by, str(v["root"]), v["snapdir"])


# -- library on a real volume ------------------------------------------------

def test_layout_check(volume):
    r, s = snapshot.check_layout(str(volume["root"]), volume["snapdir"])
    assert r.root == "/@" and s.root == "/@snapshots"


def test_missing_nested(volume):
    root = volume["root"]
    (root / "var").mkdir()
    (root / "var/cache").mkdir()                                   # plain directory
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/log"))
    assert snapshot.missing_nested(str(root)) == ["/var/cache"]
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/cache2"))
    assert snapshot.missing_nested(str(root), ("var/log", "var/cache2", "nope")) == []


def test_layout_rejects_snapshots_inside_root(volume):
    nested = volume["root"] / "nested"
    nested.mkdir()
    with pytest.raises(snapshot.SnapshotError, match="not mounted"):
        snapshot.check_layout(str(volume["root"]), nested)


def test_create_list_is_read_only(volume):
    info = create(volume, "before\x1b[31m test\n")
    assert snapshot.ID_RE.match(info["id"])
    assert info["description"] == "before [31m test"           # control chars gone
    assert info["created_by"] == "felix"
    snap = Path(info["path"])
    assert (snap / "etc/hostname").read_text() == "legion\n"
    assert not (snap / ".snapshots").exists() or not any((snap / ".snapshots").iterdir())
    with pytest.raises(OSError):
        (snap / "etc/new").write_text("x")                      # read-only snapshot
    assert [s["id"] for s in snapshot.list_snapshots(volume["snapdir"])] == [info["id"]]
    assert oct((volume["snapdir"] / info["id"] / "info.json").stat().st_mode & 0o777) == "0o644"


def test_ids_do_not_collide(volume):
    ids = {create(volume)["id"] for _ in range(3)}
    assert len(ids) == 3


def test_changes(volume):
    info = create(volume)
    etc = volume["root"] / "etc"
    (etc / "hostname").write_text("legion2\n")
    (etc / "new.conf").write_text("x\n")
    (etc / "fstab").unlink()
    (etc / "ssh/ssh_host_key").write_text("CHANGED\n")
    out = snapshot.changes(info["id"], "/etc", volume["snapdir"], volume["root"],
                           skip=("/etc/ssh",))
    assert out["added"] == ["/etc/new.conf"]
    assert out["removed"] == ["/etc/fstab"]
    assert out["changed"] == ["/etc/hostname"]                  # ssh skipped
    assert out["path"] == "/etc"


def test_changes_stays_on_the_subvolume(volume):
    """A subvolume made after the snapshot (/var/lib/flatpak) is one added
    directory, not every file in it."""
    root = volume["root"]
    (root / "var/lib").mkdir(parents=True)
    info = create(volume)
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/lib/flatpak"))
    (root / "var/lib/flatpak/app").mkdir()
    (root / "var/lib/flatpak/app/big").write_text("x")
    (root / "var/lib/new.conf").write_text("y")
    out = snapshot.changes(info["id"], "/var", volume["snapdir"], root)
    assert out["added"] == ["/var/lib/flatpak", "/var/lib/new.conf"]
    assert out["removed"] == [] and out["changed"] == []


def test_changes_limit(volume):
    info = create(volume)
    for i in range(5):
        (volume["root"] / f"etc/f{i}").write_text("x")
    out = snapshot.changes(info["id"], "etc", volume["snapdir"], volume["root"], limit=2)
    assert len(out["added"]) == 2 and out["truncated_total"] == 5


def test_changes_refuses_huge_trees(volume, monkeypatch):
    info = create(volume)
    monkeypatch.setattr(snapshot, "MAX_SCAN", 2)
    with pytest.raises(snapshot.SnapshotError, match="narrower path"):
        snapshot.changes(info["id"], "/", volume["snapdir"], volume["root"])


def test_agent_create_interval_and_pruning(volume):
    kw = {"snapdir": volume["snapdir"], "root": str(volume["root"])}
    mine = snapshot.create("mine", "felix", str(volume["root"]), volume["snapdir"])
    first = snapshot.agent_create("a1", keep=2, min_interval=0, **kw)
    with pytest.raises(snapshot.SnapshotError, match="wait 60 s"):
        snapshot.agent_create("too soon", keep=2, min_interval=60, **kw)
    snapshot.agent_create("a2", keep=2, min_interval=0, **kw)
    snapshot.agent_create("a3", keep=2, min_interval=0, **kw)
    left = snapshot.list_snapshots(volume["snapdir"])
    assert [s["description"] for s in left] == ["mine", "a2", "a3"]   # a1 pruned
    assert first["id"] not in {s["id"] for s in left}
    assert mine["id"] in {s["id"] for s in left}                     # people's kept


def test_lpkg_snapshots_pruned_separately(volume):
    kw = {"snapdir": volume["snapdir"], "root": str(volume["root"])}
    snapshot.agent_create("agent", keep=1, min_interval=0, **kw)
    for i in range(3):     # no interval: lpkg snapshots before every change
        snapshot.create_pruned(f"lpkg install p-{i}", "lpkg", keep=2, **kw)
    left = snapshot.list_snapshots(volume["snapdir"])
    assert [(s["created_by"], s["description"]) for s in left] == [
        ("agent", "agent"), ("lpkg", "lpkg install p-1"), ("lpkg", "lpkg install p-2")]


def test_delete(volume):
    info = create(volume)
    snapshot.delete(info["id"], volume["snapdir"])
    assert snapshot.list_snapshots(volume["snapdir"]) == []
    with pytest.raises(snapshot.SnapshotError):
        snapshot.delete("../etc", volume["snapdir"])


def test_rollback(volume):
    info = create(volume, "good state")
    (volume["root"] / "etc/hostname").write_text("broken\n")
    out = snapshot.rollback(info["id"], volume["snapdir"], str(volume["root"]))
    assert out["reboot_required"]
    _run("mount", volume["loop"], str(volume["top"]))
    try:
        top = volume["top"]
        assert (top / "@/etc/hostname").read_text() == "legion\n"     # new root
        old = top / out["previous_root"]
        assert (old / "etc/hostname").read_text() == "broken\n"       # kept for undo
        (top / "@/etc/writable").write_text("x")                      # not read-only
        assert (top / "@snapshots" / info["id"] / "snapshot").is_dir()
    finally:
        _run("umount", str(volume["top"]))
    # the running system (still the old @) is untouched until reboot
    assert (volume["root"] / "etc/hostname").read_text() == "broken\n"


def test_rollback_carries_nested_subvolumes(volume):
    """/var/lib/flatpak is a subvolume inside @ (recipes/flatpak). A snapshot
    leaves an empty directory there; the rollback gives the new @ a copy of the
    current one (and of subvolumes inside it), without touching the old @."""
    root = volume["root"]
    (root / "var/lib").mkdir(parents=True)
    (root / "var/lib/plain").mkdir()
    (root / "var/lib/plain/old.txt").write_text("from the snapshot\n")
    outside = volume["top"].parent / "outside"
    outside.mkdir()
    (root / "srv").symlink_to(outside)
    info = create(volume, "before flatpak apps")
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/lib/flatpak"))
    (root / "var/lib/flatpak/app.txt").write_text("installed later\n")
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/lib/flatpak/inner"))
    (root / "var/lib/flatpak/inner/x").write_text("x\n")
    (root / "opt").mkdir()
    _run("btrfs", "-q", "subvolume", "create", str(root / "opt/new"))   # no placeholder
    # a subvolume where the snapshot has real files: left alone
    (root / "var/lib/plain/old.txt").unlink()
    (root / "var/lib/plain").rmdir()
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/lib/plain"))
    (root / "var/lib/plain/now.txt").write_text("now\n")
    # the snapshot has a symlink where a subvolume's parent is now: not followed
    srv = root / "srv"
    srv.unlink()
    srv.mkdir()
    _run("btrfs", "-q", "subvolume", "create", str(srv / "data"))

    out = snapshot.rollback(info["id"], volume["snapdir"], str(root))
    assert sorted(out["carried_over"]) == ["/opt/new", "/var/lib/flatpak", "/var/lib/flatpak/inner"]
    assert sorted(out["not_carried_over"]) == ["/srv/data", "/var/lib/plain"]
    assert not (outside / "data").exists()
    _run("mount", volume["loop"], str(volume["top"]))
    try:
        new = volume["top"] / "@"
        assert (new / "var/lib/flatpak/app.txt").read_text() == "installed later\n"
        assert (new / "var/lib/flatpak/inner/x").read_text() == "x\n"
        assert (new / "opt/new").is_dir()
        (new / "var/lib/flatpak/writable").write_text("x")             # not read-only
        assert (new / "var/lib/plain/old.txt").read_text() == "from the snapshot\n"
        old = volume["top"] / out["previous_root"]
        assert (old / "var/lib/flatpak/app.txt").exists()
        assert not (old / "var/lib/flatpak/writable").exists()          # a copy, not moved
    finally:
        _run("umount", str(volume["top"]))
    assert (root / "var/lib/flatpak/app.txt").exists()                  # running system untouched


def test_rollback_skips_what_users_can_change(volume):
    """Only subvolumes on a path that root alone can change are carried: in
    a world-writable /var/tmp a user could swap a directory for a symlink
    between the check and the snapshot. Read-only subvolumes are left too."""
    root = volume["root"]
    (root / "var/tmp").mkdir(parents=True)
    (root / "var/tmp").chmod(0o1777)
    info = create(volume)
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/tmp/usersub"))
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/lib-ro"))
    _run("btrfs", "-q", "subvolume", "snapshot", "-r", str(root / "var/lib-ro"), str(root / "var/ro"))
    out = snapshot.rollback(info["id"], volume["snapdir"], str(root))
    assert sorted(out["not_carried_over"]) == ["/var/ro", "/var/tmp/usersub"]
    assert out["carried_over"] == ["/var/lib-ro"]


def test_rollback_mounts_privately(volume, monkeypatch):
    """The top level's root is 0755 once mounted: it must sit in a 0700
    directory so that nobody else can reach the new root during the rollback."""
    info = create(volume)
    seen = {}
    real = snapshot._carry_nested

    def spy(top, old, new):
        seen["parent"] = stat.S_IMODE(top.parent.stat().st_mode)
        seen["top"] = stat.S_IMODE(top.stat().st_mode)
        return real(top, old, new)

    monkeypatch.setattr(snapshot, "_carry_nested", spy)
    snapshot.rollback(info["id"], volume["snapdir"], str(volume["root"]))
    assert seen["parent"] == 0o700 and seen["top"] == 0o755


def test_rollback_failure_leaves_nothing(volume, monkeypatch):
    root = volume["root"]
    (root / "var").mkdir()
    info = create(volume)
    _run("btrfs", "-q", "subvolume", "create", str(root / "var/log"))

    def broken(*a):
        raise OSError("no")

    monkeypatch.setattr(snapshot.os, "rename", broken)
    with pytest.raises(snapshot.SnapshotError, match="nothing changed"):
        snapshot.rollback(info["id"], volume["snapdir"], str(root))
    monkeypatch.undo()
    _run("mount", volume["loop"], str(volume["top"]))
    try:
        assert sorted(p.name for p in volume["top"].iterdir()) == ["@", "@home", "@snapshots"]
    finally:
        _run("umount", str(volume["top"]))


# -- helper protocol and polkit ----------------------------------------------

def serve_once(handler):
    a, b = socket.socketpair()
    t = threading.Thread(target=snapshotd.serve, args=(b, handler))
    t.start()
    return a, t


def test_helper_passes_peer_credentials():
    seen = {}

    def handler(req, pid, uid):
        seen.update(req=req, pid=pid, uid=uid)
        return {"error": "nope"}

    a, t = serve_once(handler)
    a.sendall(b'{"op": "create", "description": "x"}\n')
    reply = json.loads(a.makefile("rb").readline())
    t.join()
    assert reply == {"error": "nope"}
    assert seen["pid"] == os.getpid() and seen["uid"] == os.getuid()


def test_helper_rejects_garbage():
    a, t = serve_once(lambda *x: pytest.fail("handler called"))
    a.sendall(b"not json\n")
    assert json.loads(a.makefile("rb").readline()) == {"error": "expected one JSON object"}
    t.join()


@pytest.mark.parametrize("request_, auth, error", [
    ({"op": "delete", "id": "x"}, True, "only 'create'"),
    ({"op": "rollback", "id": "x"}, True, "only 'create'"),
    ({"op": "create"}, True, "description is required"),
    ({"op": "create", "description": "x"}, False, "not authorized by polkit"),
])
def test_handle_refuses(request_, auth, error):
    reply = snapshotd.handle(request_, 1, 1, auth=lambda *a: auth,
                             create=lambda d: pytest.fail("created"))
    assert error in reply["error"]


def test_handle_creates_when_authorized():
    got = []
    reply = snapshotd.handle({"op": "create", "description": "before x"}, 10, 20,
                             auth=lambda action, pid, uid: got.append((action, pid, uid)) or True,
                             create=lambda d: {"id": "20261210-120000", "description": d})
    assert reply["snapshot"]["description"] == "before x"
    assert got == [("lfs.ainative.snapshot.create", 10, 20)]


def test_pkcheck_call():
    calls = []

    class P:
        returncode = 0

    def run(argv, **kw):
        calls.append(argv)
        return P()

    assert snapshotd.authorized("a.b", os.getpid(), 1000, run=run)
    pid, start, uid = calls[0][-1].split(",")
    assert calls[0][:4] == ["pkcheck", "--action-id", "a.b", "--process"]
    assert pid == str(os.getpid()) and start.isdigit() and uid == "1000"
    P.returncode = 2                         # "would need authentication" is a no
    assert not snapshotd.authorized("a.b", os.getpid(), 1000, run=run)
    assert not snapshotd.authorized("a.b", 999999999, 1000, run=run)   # no such process


# -- MCP server over a real Unix socket ----------------------------------------

def test_mcp_create_snapshot_through_helper(tmp_path, monkeypatch):
    path = str(tmp_path / "helper.sock")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen()

    def accept():
        conn, _ = server.accept()
        with conn:
            snapshotd.serve(conn, lambda req, pid, uid: {"snapshot": {
                "id": "20261210-120000", "created": "now", "description": req["description"],
                "created_by": "agent", "kernel": "7.3.8-ai", "path": "/x"}})

    t = threading.Thread(target=accept)
    t.start()
    monkeypatch.setattr(mcp_snapshot, "SOCKET", path)
    info = mcp_snapshot.create_snapshot("before enabling bluetooth")
    t.join()
    server.close()
    assert info["description"] == "before enabling bluetooth"
    assert "path" not in info


def test_mcp_create_without_helper(tmp_path, monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    monkeypatch.setattr(mcp_snapshot, "SOCKET", str(tmp_path / "none.sock"))
    with pytest.raises(ToolError, match="ai-snapshot.socket"):
        mcp_snapshot.create_snapshot("x")


def test_mcp_tools_and_annotations():
    import asyncio
    tools = {t.name: t for t in asyncio.run(mcp_snapshot.server.list_tools())}
    assert set(tools) == {"list_snapshots", "snapshot_changes", "create_snapshot",
                          "backup_status"}
    assert tools["list_snapshots"].annotations.read_only_hint
    assert tools["snapshot_changes"].annotations.read_only_hint
    assert not tools["create_snapshot"].annotations.read_only_hint
    assert tools["create_snapshot"].annotations.destructive_hint is False


def test_mcp_changes_respects_never_read(volume, tmp_path, monkeypatch):
    info = create(volume)
    (volume["root"] / "etc/ssh/ssh_host_key").write_text("CHANGED\n")
    (volume["root"] / "etc/hostname").write_text("x\n")
    cfg = tmp_path / "agent.toml"
    cfg.write_text('[privacy]\nnever_read = ["/etc/ssh"]\n')
    monkeypatch.setenv("AI_AGENT_CONFIG", str(cfg))
    monkeypatch.setenv("AI_SNAPSHOT_DIR", str(volume["snapdir"]))
    out = snapshot.changes(info["id"], "/etc", volume["snapdir"], volume["root"],
                           skip=mcp_snapshot._never_read())
    assert out["changed"] == ["/etc/hostname"]
    assert [s["id"] for s in mcp_snapshot.list_snapshots()] == [info["id"]]


# -- CLI ---------------------------------------------------------------------

def test_cli_refuses_without_root(monkeypatch, capsys):
    from ai_agent import snapshot_cli
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    for cmd in (["create", "x"], ["delete", "20261210-120000"], ["rollback", "20261210-120000"]):
        assert snapshot_cli.main(cmd) == 1
    assert "needs root" in capsys.readouterr().err
