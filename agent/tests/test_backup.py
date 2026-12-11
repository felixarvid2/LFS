"""ai-backup: hourly snapshots of /home, backups to an external disk.

The `system` tests use two real btrfs file systems on loop devices: the
laptop's (@ at the root, @home at <root>/home, @snapshots at
<root>/.snapshots) and a backup disk. They need root, btrfs-progs and loop
devices, and are skipped otherwise.
"""

import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ai_agent import backup, health, snapshot

TZ = dt.timezone.utc


def t(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)


# -- retention ---------------------------------------------------------------------

def test_retention_hourly_daily_weekly():
    # Every hour from Tuesday 1 December 00:30 to Thursday 10 December 23:30.
    start = t("2026-12-01T00:30:00")
    items = [(f"{i:03}", start + dt.timedelta(hours=i)) for i in range(24 * 10)]
    when = dict(items)
    kept = backup.retention(items, (24, 7, 4, 0))
    hourly = {i for i, w in items if w.date() == dt.date(2026, 12, 10)}
    daily = {i for i, w in items if w.hour == 23 and w.day >= 4}      # 4..10 December
    # weekly: ISO weeks 50 (from 7 Dec) and 49 (to 6 Dec), both already in daily
    assert kept == hourly | daily
    assert len(kept) == 24 + 6
    assert not {i for i in kept if when[i].day <= 3}
    assert backup.retention(items, (0, 0, 2, 0)) == {"239", "143"}       # 10 Dec, 6 Dec 23:30


def test_retention_exact():
    items = [("a", t("2026-11-02T10:00")), ("b", t("2026-11-02T11:00")),
             ("c", t("2026-11-03T09:00")), ("d", t("2026-11-03T09:30")),
             ("e", t("2026-12-20T08:00"))]
    assert backup.retention(items, (0, 0, 0, 0)) == {"e"}              # the newest, always
    assert backup.retention(items, (2, 0, 0, 0)) == {"e", "d"}         # 09:30 beats 09:00
    assert backup.retention(items, (0, 2, 0, 0)) == {"e", "d"}
    assert backup.retention(items, (0, 3, 0, 0)) == {"e", "d", "b"}    # newest of 11-02
    assert backup.retention(items, (0, 0, 0, 2)) == {"e", "d"}         # Dec, Nov
    assert backup.retention([], (1, 1, 1, 1)) == set()


# -- state, status and the health check --------------------------------------------

NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=TZ)


def test_status_text_and_health(tmp_path):
    state = tmp_path / "ai-backup" / "state.json"
    by_label = tmp_path / "by-label"
    by_label.mkdir()
    assert health.backups(tmp_path / "missing" / "state.json", NOW) == []   # not installed
    state.parent.mkdir()
    [never] = health.backups(state, NOW)
    assert (never["id"], never["severity"]) == ("backup:never", "info")

    backup.update_state({"home_snapshot": {"time": "2026-12-20T11:00:00+00:00",
                                           "id": "20261220-110000", "count": 30}}, state)
    backup.update_state({"last_backup": {
        "time": "2026-12-19T20:00:00+00:00", "label": "ai-backup", "encrypted": True,
        "host": "legion", "disk_free_gb": 812.5,
        "root": {"id": "20261219-200000", "incremental": True, "pruned": []},
        "home": {"id": "20261219-200000", "incremental": True, "pruned": []}}}, state)
    assert oct(state.stat().st_mode & 0o777) == "0o644"
    assert health.backups(state, NOW) == []

    st = backup.status(state, by_label=by_label)
    assert st["disk_attached"] is False
    out = backup.text(st)
    assert "Home snapshots: 30" in out and "root 20261219-200000 (incremental)" in out
    assert "812.5 GB free" in out and "not attached" in out
    assert backup.status(state, by_label=None)["disk_attached"] is None

    later = NOW + dt.timedelta(days=9)
    found = {f["id"]: f for f in health.backups(state, later)}
    assert set(found) == {"home-snapshots:stale", "backup:old:1"}
    assert found["backup:old:1"]["title"] == "The last backup is 9 days old"
    # a week later it is notified again
    assert "backup:old:2" in {f["id"] for f in health.backups(state, NOW + dt.timedelta(days=15))}

    data = json.loads(state.read_text())
    data["last_backup"]["encrypted"] = False
    state.write_text(json.dumps(data))
    assert [f["id"] for f in health.backups(state, NOW)] == ["backup:unencrypted"]


def test_mcp_backup_status(tmp_path, monkeypatch):
    from ai_agent import mcp_snapshot
    monkeypatch.setenv("AI_BACKUP_STATE", str(tmp_path / "state.json"))
    backup.update_state({"last_error": {"time": "x", "error": "disk full"}})
    st = mcp_snapshot.backup_status()
    assert st["last_error"]["error"] == "disk full" and st["disk_attached"] is None


def test_cli_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AI_BACKUP_STATE", str(tmp_path / "state.json"))
    assert backup.main(["status"]) == 0
    assert "Last backup: never" in capsys.readouterr().out


# -- on real btrfs file systems ---------------------------------------------------

def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True)


def _loop(img: Path, size_mb: int) -> str:
    with open(img, "wb") as f:
        f.truncate(size_mb * 1024 * 1024)
    return subprocess.run(["losetup", "-f", "--show", str(img)], check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def system(tmp_path):
    if os.geteuid() != 0 or not shutil.which("mkfs.btrfs"):
        pytest.skip("needs root and btrfs-progs")
    loops = []
    try:
        loops.append(_loop(tmp_path / "laptop.img", 256))
        loops.append(_loop(tmp_path / "disk.img", 256))
    except (subprocess.CalledProcessError, FileNotFoundError):
        for lo in loops:
            subprocess.run(["losetup", "-d", lo], capture_output=True)
        pytest.skip("no loop devices")
    top, root = tmp_path / "top", tmp_path / "root"
    top.mkdir()
    root.mkdir()
    laptop, disk = loops
    try:
        _run("mkfs.btrfs", "-q", "-f", laptop)
        _run("mkfs.btrfs", "-q", "-f", "-L", "ai-backup-test", disk)
        _run("mount", laptop, str(top))
        for sv in ("@", "@home", "@snapshots"):
            _run("btrfs", "subvolume", "create", str(top / sv))
        _run("umount", str(top))
        _run("mount", "-o", "subvol=@", laptop, str(root))
        for d, sv in ((".snapshots", "@snapshots"), ("home", "@home")):
            (root / d).mkdir()
            _run("mount", "-o", f"subvol={sv}", laptop, str(root / d))
        (root / "etc").mkdir()
        (root / "etc/hostname").write_text("legion\n")
        user = root / "home/felix"
        (user / "Dokument").mkdir(parents=True)
        (user / "Dokument/plan.txt").write_text("version 1\n")
        os.chown(user / "Dokument/plan.txt", 1000, 1000)
        by_label = tmp_path / "by-label"
        by_label.mkdir()
        (by_label / "ai-backup-test").symlink_to(disk)
        by_uuid = tmp_path / "by-uuid"
        by_uuid.mkdir()
        uuid = subprocess.run(["blkid", "-s", "UUID", "-o", "value", disk], check=True,
                              capture_output=True, text=True).stdout.strip()
        (by_uuid / uuid).symlink_to(disk)
        (tmp_path / "mnt").mkdir()
        enrolled = tmp_path / "state" / "disk.json"
        assert backup.enroll("ai-backup-test", by_label, by_uuid, enrolled)["uuid"] == uuid
        yield {"root": root, "snapdir": root / ".snapshots", "home": str(root / "home"),
               "by_label": by_label, "by_uuid": by_uuid, "enrolled": enrolled,
               "mount": tmp_path / "mnt", "uuid": uuid,
               "state": tmp_path / "state" / "state.json", "disk": disk, "user": user}
    finally:
        subprocess.run(["umount", str(tmp_path / "mnt")], capture_output=True)
        subprocess.run(["umount", "-R", str(root)], capture_output=True)
        subprocess.run(["umount", str(top)], capture_output=True)
        for lo in loops:
            subprocess.run(["losetup", "-d", lo], capture_output=True)


def snap_home(s):
    return backup.snapshot_home(s["snapdir"], s["home"], state=s["state"])


def run(s):
    return backup.run(s["snapdir"], str(s["root"]), s["home"], "ai-backup-test", s["by_label"],
                      s["mount"], state=s["state"], by_uuid=s["by_uuid"],
                      enrolled_path=s["enrolled"])


def test_home_snapshots_and_restore(system):
    s = system
    first = snap_home(s)
    hdir = s["snapdir"] / "home"
    assert oct(hdir.stat().st_mode & 0o777) == "0o700"
    snap = hdir / first["created"] / "snapshot"
    assert (snap / "felix/Dokument/plan.txt").read_text() == "version 1\n"
    # the root snapshots do not see it, and it is read-only
    assert snapshot.list_snapshots(s["snapdir"]) == []
    with pytest.raises(OSError):
        (snap / "felix/x").write_text("no")
    assert backup.load_state(s["state"])["home_snapshot"]["id"] == first["created"]

    (s["user"] / "Dokument/plan.txt").write_text("version 2, broken\n")
    restored = backup.restore(first["created"], str(s["user"] / "Dokument/plan.txt"),
                              s["snapdir"], s["home"])
    assert restored.name == f"plan.txt.restored-{first['created']}"
    assert restored.read_text() == "version 1\n"
    assert (restored.stat().st_uid, restored.stat().st_gid) == (1000, 1000)
    assert (s["user"] / "Dokument/plan.txt").read_text() == "version 2, broken\n"
    with pytest.raises(backup.BackupError, match="exists already"):
        backup.restore(first["created"], str(s["user"] / "Dokument/plan.txt"),
                       s["snapdir"], s["home"])
    with pytest.raises(backup.BackupError, match="not under"):
        backup.restore(first["created"], str(s["root"] / "etc/hostname"),
                       s["snapdir"], s["home"])
    with pytest.raises(backup.BackupError, match="not in snapshot"):
        backup.restore(first["created"], str(s["user"] / "nope"), s["snapdir"], s["home"])
    # a directory that is a symlink out of the snapshot
    (s["user"] / "out").symlink_to(s["root"] / "etc")
    second = snap_home(s)
    with pytest.raises(backup.BackupError, match="leads out"):
        backup.restore(second["created"], str(s["user"] / "out/hostname"),
                       s["snapdir"], s["home"])

    # two in the same hour: the older is pruned
    assert second["deleted"] == [first["created"]]
    assert [x["id"] for x in backup.list_home(s["snapdir"])] == [second["created"]]


def test_layout_without_a_home_subvolume(tmp_path, system):
    s = system
    plain = s["root"] / "plain"
    plain.mkdir()
    with pytest.raises(backup.BackupError, match="not a btrfs subvolume of its own"):
        backup.snapshot_home(s["snapdir"], str(plain), state=s["state"])


def test_backup_full_then_incremental(system, monkeypatch):
    s = system
    monkeypatch.setattr(backup, "host_name", lambda: "legion")
    assert backup.run(s["snapdir"], str(s["root"]), s["home"], "absent", s["by_label"],
                      s["mount"], state=s["state"]) is None

    first = run(s)
    assert first["root"]["incremental"] is False and first["home"]["incremental"] is False
    assert first["encrypted"] is False and first["label"] == "ai-backup-test"
    assert not os.path.ismount(s["mount"])          # mounted by us, unmounted again
    assert first["encrypted"] is False
    # the laptop keeps one backup snapshot of each, as the next parent
    local = [x for x in snapshot.list_snapshots(s["snapdir"]) if x["created_by"] == "backup"]
    assert [x["id"] for x in local] == [first["root"]["id"]]

    (s["user"] / "Dokument/plan.txt").write_text("version 2\n")
    (s["user"] / "big.bin").write_bytes(os.urandom(1 << 20))
    second = run(s)
    assert second["root"]["incremental"] is True and second["home"]["incremental"] is True
    # the same day: the first one on the disk is pruned, and so is its local parent
    assert second["home"]["pruned"] == [first["home"]["id"]]
    assert [x["id"] for x in backup.list_home(s["snapdir"])] == [second["home"]["id"]]

    _run("mount", s["disk"], str(s["mount"]))
    try:
        home = s["mount"] / "legion/home"
        assert [d.name for d in home.iterdir()] == [second["home"]["id"]]
        copy = home / second["home"]["id"]
        assert (copy / "snapshot/felix/Dokument/plan.txt").read_text() == "version 2\n"
        assert (copy / "snapshot/felix/big.bin").stat().st_size == 1 << 20
        info = json.loads((copy / "info.json").read_text())
        assert info["parent"] == first["home"]["id"] and info["host"] == "legion"
        root_copy = s["mount"] / "legion/root" / second["root"]["id"]
        assert (root_copy / "snapshot/etc/hostname").read_text() == "legion\n"
        # mounted by someone else (the desktop): refused, nothing copied
        assert backup.mounted_at(Path(os.path.realpath(s["disk"]))) == [s["mount"]]
        with pytest.raises(backup.BackupError, match="mounted at"):
            run(s)
    finally:
        subprocess.run(["umount", str(s["mount"])], capture_output=True)
    listing = backup.disk_backups("ai-backup-test", s["by_label"], s["mount"], s["by_uuid"],
                                  s["enrolled"])
    assert [b["id"] for b in listing["root"]] == [second["root"]["id"]]
    assert not os.path.ismount(s["mount"])
    third = run(s)
    assert third["home"]["incremental"] is True

    st = backup.load_state(s["state"])
    assert st["last_backup"]["home"]["id"] == third["home"]["id"]
    assert st["last_error"] is None


def test_an_incomplete_copy_is_removed_and_a_lost_parent_means_full(system, monkeypatch):
    s = system
    monkeypatch.setattr(backup, "host_name", lambda: "legion")
    first = run(s)
    _run("mount", s["disk"], str(s["mount"]))
    try:
        # a copy whose receive was cut off: no info.json
        broken = s["mount"] / "legion/home/20991231-235959"
        broken.mkdir()
        _run("btrfs", "subvolume", "create", str(broken / "snapshot"))
        # and the parent gone from the disk
        snapshot.delete(first["home"]["id"], s["mount"] / "legion/home")
    finally:
        _run("umount", str(s["mount"]))
    second = run(s)
    assert second["home"]["incremental"] is False and second["root"]["incremental"] is True
    _run("mount", s["disk"], str(s["mount"]))
    try:
        assert [d.name for d in (s["mount"] / "legion/home").iterdir()] == [second["home"]["id"]]
    finally:
        _run("umount", str(s["mount"]))


def test_only_the_enrolled_disk(system, tmp_path):
    s = system
    s["enrolled"].write_text(json.dumps({"uuid": "00000000-dead-beef-0000-000000000000"}))
    with pytest.raises(backup.BackupError, match="not the enrolled backup disk"):
        run(s)
    s["enrolled"].unlink()
    with pytest.raises(backup.BackupError, match="no backup disk is enrolled"):
        run(s)
    assert "enrolled" in backup.load_state(s["state"])["last_error"]["error"]
    # nothing was copied, and no snapshot was taken
    assert snapshot.list_snapshots(s["snapdir"]) == []
    _run("mount", s["disk"], str(s["mount"]))
    try:
        assert list(s["mount"].iterdir()) == []
    finally:
        _run("umount", str(s["mount"]))


def _plant(s, setup):
    """Write to the backup disk as someone else could (owner of the disk)."""
    _run("mount", s["disk"], str(s["mount"]))
    try:
        setup(s["mount"])
    finally:
        _run("umount", str(s["mount"]))


def test_symlinks_on_the_disk_are_refused(system, monkeypatch):
    s = system
    monkeypatch.setattr(backup, "host_name", lambda: "legion")
    # a user's own subvolume, and a "broken copy" on the disk pointing at it
    victim = s["user"] / "data"
    _run("btrfs", "subvolume", "create", str(victim))
    (victim / "important.txt").write_text("keep me\n")

    def lure(top):
        d = top / "legion/home/20200101-000000"
        d.mkdir(parents=True)
        (d / "snapshot").symlink_to(victim)
    _plant(s, lure)
    with pytest.raises(backup.BackupError, match="symlink"):
        run(s)
    assert (victim / "important.txt").read_text() == "keep me\n"

    def redirect(top):
        subprocess.run(["rm", "-r", str(top / "legion/home/20200101-000000")], check=True)
        (top / "legion/home").rmdir()
        (top / "legion/home").symlink_to(s["snapdir"])
    _plant(s, redirect)
    first = snapshot.create("lpkg", "lpkg", str(s["root"]), s["snapdir"])
    with pytest.raises(backup.BackupError, match="symlink"):
        run(s)
    # the system's snapshots are untouched, and no copy of /home landed in them
    assert [x["id"] for x in snapshot.list_snapshots(s["snapdir"])
            if x["created_by"] == "lpkg"] == [first["id"]]
    assert not any((s["snapdir"] / x["id"] / "snapshot/felix").exists()
                   for x in snapshot.list_snapshots(s["snapdir"]))
    assert not os.path.ismount(s["mount"])


def test_restore_never_writes_through_a_symlink(system):
    s = system
    first = snap_home(s)
    # after the snapshot, the user swaps Dokument for a link to /etc
    (s["user"] / "Dokument").rename(s["user"] / "Dokument.old")
    (s["user"] / "Dokument").symlink_to(s["root"] / "etc")
    with pytest.raises(backup.BackupError, match="goes through a symlink"):
        backup.restore(first["created"], str(s["user"] / "Dokument/plan.txt"),
                       s["snapdir"], s["home"])
    assert sorted(p.name for p in (s["root"] / "etc").iterdir()) == ["hostname"]
    # the walk itself does not follow a link either (a swap after the check)
    with pytest.raises(OSError):
        backup._open_dir(s["user"] / "Dokument")
    assert not list(Path(s["home"]).glob(".ai-restore-*"))


def test_send_keeps_file_names_out_of_the_state(tmp_path, capsys):
    if shutil.which("btrfs") is None:
        pytest.skip("needs btrfs-progs")
    plain = tmp_path / "not-a-subvolume"
    plain.mkdir()
    (tmp_path / "dest").mkdir()
    with pytest.raises(backup.BackupError) as err:
        backup.send(plain, None, tmp_path / "dest")
    assert str(err.value).endswith("see journalctl -u ai-backup")
    assert "btrfs send/receive of" in capsys.readouterr().err


def test_a_failed_backup_is_recorded_and_cleaned_up(system, monkeypatch):
    s = system
    monkeypatch.setattr(backup, "host_name", lambda: "legion")

    def broken_send(source, parent, dest_dir):
        raise backup.BackupError("btrfs send/receive failed: No space left on device")
    monkeypatch.setattr(backup, "send", broken_send)
    with pytest.raises(backup.BackupError, match="No space left"):
        run(s)
    st = backup.load_state(s["state"])
    assert "No space left" in st["last_error"]["error"] and "last_backup" not in st
    assert not os.path.ismount(s["mount"])
    # no backup snapshot is left behind on the laptop
    assert [x for x in snapshot.list_snapshots(s["snapdir"]) if x["created_by"] == "backup"] == []


def test_the_mount_and_lock_parent_is_private(tmp_path, monkeypatch):
    """A filesystem mounted on disk/ hides disk/'s own mode: the parent must be
    0700, even when a manual run creates it or finds it created with the umask."""
    calls = []
    monkeypatch.setattr(backup, "_run", lambda cmd, what: calls.append(cmd))
    parent = tmp_path / "run" / "ai-backup"
    backup._mount(Path("/dev/null"), parent / "disk")
    assert parent.stat().st_mode & 0o777 == 0o700
    assert calls and calls[0][-1] == str(parent / "disk")
    parent.chmod(0o755)
    lock = backup._locked(parent / "backup.lock")
    lock.close()
    assert parent.stat().st_mode & 0o777 == 0o700
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    with pytest.raises(backup.BackupError):
        backup._mount(Path("/dev/null"), link / "disk")
