"""ai-historyd: a person's own files in the snapshots of /home.

The `system` tests use a real btrfs file system on a loop device (from
test_backup.py) and a client process that really is another user.
"""

import json
import os
import pwd
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from ai_agent import backup, history
from test_backup import system  # noqa: F401  (a fixture)


def account(name, uid, home):
    return pwd.struct_passwd((name, "x", uid, uid, "", home, "/bin/sh"))


def test_only_people_with_a_home():
    def ask(pw):
        return history.person(pw.pw_uid, getpwuid=lambda uid: pw)

    assert ask(account("felix", 1000, "/home/felix")).pw_name == "felix"
    for pw in (account("ai", 980, "/var/lib/ai"),
               account("ai", 1001, "/home/ai"),              # whatever its uid
               account("root", 0, "/root"),
               account("svc", 200, "/home/svc"),
               account("nixbld1", 30001, "/var/empty"),
               account("sub", 100000, "/home/sub"),          # a container's user
               account("odd", 1002, "/home"),
               account("odd", 1002, "/home/../root"),
               account("odd", 1002, "/homes/odd")):
        with pytest.raises(history.HistoryError):
            ask(pw)
    with pytest.raises(history.HistoryError):
        history.person(4_000_000)


CLIENT = r"""
import json, os, socket, sys
s = socket.socket(socket.AF_UNIX)
s.connect("\0" + sys.argv[1])
data, fds, _, _ = socket.recv_fds(s, 65536, 250)
while not data.endswith(b"\n"):
    more = s.recv(65536)
    if not more: break
    data += more
reply = json.loads(data)
out = {"reply": reply, "fds": len(fds), "uid": os.getuid()}
def attempt(path, flags=os.O_RDONLY, fd=None):
    try:
        f = os.open(path, flags, dir_fd=fd)
    except OSError as e:
        return e.strerror
    try:
        return os.read(f, 100).decode()
    except IsADirectoryError:
        return sorted(os.listdir(f))
out["plan"] = [attempt("Dokument/plan.txt", fd=f) for f in fds]
if fds:
    f = fds[0]
    out["write"] = attempt("Dokument/plan.txt", os.O_WRONLY, f)
    out["mine_secret"] = attempt("hemligt.txt", fd=f)
    out["other"] = attempt("../anna/dagbok.txt", fd=f)
    out["up"] = attempt("../../..", fd=f)
    out["up_more"] = attempt("../../../..", fd=f)
print(json.dumps(out))
"""


def ask_as(uid, sysd, accounts):
    """Connect as `uid`; the server becomes that user in a child process."""
    name = f"ai-history-test-{os.getpid()}-{uid}"
    listener = socket.socket(socket.AF_UNIX)
    listener.bind("\0" + name)
    listener.listen(1)
    client = subprocess.Popen(["/usr/bin/python3", "-I", "-c", CLIENT, name], user=uid, group=uid,
                              extra_groups=[], cwd="/", stdout=subprocess.PIPE, text=True)
    sock, _ = listener.accept()
    pid = os.fork()
    if pid == 0:
        try:
            history.serve(sock, sysd["snapdir"], sysd["home"],
                          getpwuid=lambda u: accounts[u])
            assert os.getresuid() == (uid,) * 3 or uid not in accounts or accounts[uid].pw_name == "ai"
        except BaseException as exc:
            print(repr(exc), file=sys.stderr)
            os._exit(1)
        os._exit(0)
    sock.close()
    listener.close()
    out, _ = client.communicate(timeout=30)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    return json.loads(out)


def test_a_persons_own_files_and_nothing_else(system):  # noqa: F811
    home = Path(system["home"])
    felix, anna = home / "felix", home / "anna"
    anna.mkdir()
    for d, uid in ((felix, 1000), (anna, 1001)):
        os.chown(d, uid, uid)
        d.chmod(0o755)                       # so that only the file's own mode protects it
    (anna / "dagbok.txt").write_text("annas\n")
    os.chown(anna / "dagbok.txt", 1001, 1001)
    (anna / "dagbok.txt").chmod(0o600)
    (felix / "hemligt.txt").write_text("mitt\n")
    os.chown(felix / "hemligt.txt", 1000, 1000)
    (felix / "hemligt.txt").chmod(0o600)

    def snap():
        return backup.snapshot.create("x", "ai-backup", system["home"], backup.home_dir(system["snapdir"]))

    top = backup.home_dir(system["snapdir"])
    top.mkdir(mode=0o700)
    first = snap()["id"]
    (felix / "Dokument/plan.txt").write_text("version 2\n")
    second = snap()["id"]
    accounts = {1000: account("felix", 1000, str(felix)), 1001: account("anna", 1001, str(anna)),
                1002: account("ny", 1002, str(home / "ny")), 1003: account("ai", 1003, str(home / "ai"))}

    r = ask_as(1000, system, accounts)
    assert r["uid"] == 1000 and r["fds"] == 2
    assert r["reply"]["home"] == str(felix)
    assert [s["id"] for s in r["reply"]["snapshots"]] == [second, first]
    assert r["plan"] == ["version 2\n", "version 1\n"]
    assert r["mine_secret"] == "mitt\n"
    assert r["write"] == "Read-only file system"
    assert r["other"] == "Permission denied"
    assert r["up"] == r["up_more"] == "Permission denied"

    # An account newer than the snapshots, and the agent
    assert ask_as(1002, system, accounts)["reply"]["snapshots"] == []
    r = ask_as(1003, system, accounts)
    assert r["fds"] == 0 and "not a person" in r["reply"]["error"]


def test_a_link_in_place_of_the_home_is_not_followed(tmp_path):
    (tmp_path / "home/anna").mkdir(parents=True)
    (tmp_path / "home/felix").symlink_to("anna")
    top = os.open(tmp_path / "home", os.O_PATH | os.O_DIRECTORY)
    uid = os.getuid()
    assert history.open_home(top, ("felix",), uid) is None
    assert history.open_home(top, ("anna",), uid + 1) is None       # someone else's
    fd = history.open_home(top, ("anna",), uid)
    assert fd is not None
    os.close(fd)
    os.close(top)


def test_no_snapshots_is_an_empty_list(tmp_path):
    a, b = socket.socketpair()
    pw = account("felix", 1000, "/home/felix")
    t = threading.Thread(target=history.serve, args=(a, tmp_path),
                         kwargs={"getpwuid": lambda u: pw, "drop": lambda p: None})
    with a, b:
        # socketpair: the peer is this process, whatever its uid
        uid = os.getuid()
        if not history.FIRST_UID <= uid <= history.LAST_UID:
            assert "not a person" in history.serve(a, tmp_path, getpwuid=lambda u: pw)["error"]
            assert json.loads(b.recv(4096))["error"]
        else:
            t.start()
            assert json.loads(b.recv(4096)) == {"home": "/home/felix", "snapshots": []}
            t.join()


def test_an_error_does_not_name_the_systems_paths(monkeypatch):
    def fail(snapdir):
        raise PermissionError(13, "Permission denied", "/.snapshots/home/x")

    monkeypatch.setattr(history, "tops", fail)
    monkeypatch.setattr(history, "peer_credentials", lambda s: (1, 1000, 1000))
    a, b = socket.socketpair()
    with a, b:
        r = history.serve(a, getpwuid=lambda u: account("felix", 1000, "/home/felix"))
    assert r == {"error": "the snapshots cannot be read: Permission denied"}


def test_a_caller_that_has_gone_is_not_a_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "peer_credentials", lambda s: (1, 1000, 1000))
    a, b = socket.socketpair()
    b.close()
    with a:
        r = history.serve(a, tmp_path, getpwuid=lambda u: account("felix", 1000, "/home/felix"),
                          drop=lambda pw: None)
    assert r == {"home": "/home/felix", "snapshots": []}
