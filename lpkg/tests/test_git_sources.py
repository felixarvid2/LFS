import hashlib
import http.server
import json
import subprocess
import threading
from pathlib import Path

import pytest

from test_lpkg import env  # noqa: F401  (fixture)
import lpkg


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "init.defaultBranch=main", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(tmp: Path, name: str, files: dict[str, bytes]) -> tuple[Path, str]:
    repo = tmp / "upstream" / name
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    for path, data in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_bytes(data)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    return repo, git(repo, "rev-parse", "HEAD")


def write_git_recipe(tmp: Path, name: str, url: str, commit: str, script: str,
                     extra_source: str = "") -> None:
    d = tmp / "recipes" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "recipe.toml").write_text(
        f'[package]\nname = "{name}"\nversion = "1.0"\n\n'
        f'[[source]]\ngit = "{url}"\ncommit = "{commit}"\n{extra_source}\n'
        f"[build]\nscript = '''\n{script}\n'''\n")


def test_git_source_builds_pinned_commit(env):
    tmp, root, args = env
    repo, first = make_repo(tmp, "tool", {"tool.sh": b"echo one\n"})
    (repo / "tool.sh").write_text("echo two\n")
    git(repo, "commit", "-q", "-am", "two")       # upstream moves on

    write_git_recipe(tmp, "tool", repo.as_uri(), first,
                     'test "$(git rev-parse HEAD)" = "' + first + '"\n'
                     'install -Dm755 tool.sh "$PKG/usr/bin/tool"')
    assert lpkg.main(args + ["install", "tool"]) == 0
    assert (root / "usr/bin/tool").read_text() == "echo one\n"


def test_git_source_commit_must_be_full_and_present(env, capsys):
    tmp, root, args = env
    repo, head = make_repo(tmp, "tool", {"a": b"x"})
    write_git_recipe(tmp, "short", repo.as_uri(), head[:12], "true")
    assert lpkg.main(args + ["build", "short"]) != 0
    assert "full 40-character commit id" in capsys.readouterr().err

    write_git_recipe(tmp, "absent", repo.as_uri(), "0" * 40, "true")
    assert lpkg.main(args + ["build", "absent"]) != 0
    assert "not found" in capsys.readouterr().err


def test_git_mirror_fetches_new_commits(env):
    tmp, root, args = env
    repo, first = make_repo(tmp, "tool", {"v": b"1\n"})
    write_git_recipe(tmp, "tool", repo.as_uri(), first, 'install -Dm644 v "$PKG/usr/share/v"')
    assert lpkg.main(args + ["install", "tool"]) == 0

    (repo / "v").write_text("2\n")
    git(repo, "commit", "-q", "-am", "two")
    second = git(repo, "rev-parse", "HEAD")
    write_git_recipe(tmp, "tool", repo.as_uri(), second, 'install -Dm644 v "$PKG/usr/share/v"')
    assert lpkg.main(args + ["install", "tool"]) == 0
    assert (root / "usr/share/v").read_text() == "2\n"


class LfsServer:
    """Minimal git-lfs batch API: POST <repo>.git/info/lfs/objects/batch."""

    def __init__(self, objects: dict[str, bytes]):
        self.objects = objects
        self.requests: list[dict] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                server.requests.append(body)
                base = f"http://127.0.0.1:{self.server.server_port}"
                out = {"objects": [
                    {"oid": o["oid"], "size": o["size"],
                     "actions": {"download": {"href": f"{base}/obj/{o['oid']}",
                                              "header": {"X-Test": "1"}}}}
                    for o in body["objects"]]}
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                data = server.objects[self.path.rsplit("/", 1)[1]]
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/org/repo"

    def close(self):
        self.httpd.shutdown()


def pointer(data: bytes) -> bytes:
    return (b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:" + hashlib.sha256(data).hexdigest().encode() + b"\n"
            b"size " + str(len(data)).encode() + b"\n")


@pytest.mark.parametrize("tamper", [False, True])
def test_lfs_objects_are_fetched_and_verified(env, tamper, capsys):
    tmp, root, args = env
    image = b"\x89PNG fake wallpaper" * 100
    oid = hashlib.sha256(image).hexdigest()
    lfs = LfsServer({oid: image + (b"!" if tamper else b"")})
    try:
        repo, head = make_repo(tmp, "walls", {"bg/one.png": pointer(image),
                                              "README": b"not a pointer\n"})
        write_git_recipe(tmp, "walls", repo.as_uri(), head,
                         'install -Dm644 bg/one.png "$PKG/usr/share/backgrounds/one.png"',
                         extra_source="lfs = true")
        src = lpkg.load_recipe("walls", tmp / "recipes").sources[0]
        src.url = lfs.url                      # LFS API lives at the "upstream" URL
        ctx = lpkg.Context(root=root, db_path=tmp / "db", cache=tmp / "cache",
                           recipes=tmp / "recipes")
        mirror = lpkg._git_mirror(ctx, lpkg.Source(url=repo.as_uri(), sha256="",
                                                   filename="walls", commit=head))
        dest = tmp / "co"
        if tamper:
            with pytest.raises(lpkg.LpkgError, match="checksum or size mismatch"):
                lpkg._git_checkout(ctx, src, mirror, dest)
            return
        lpkg._git_checkout(ctx, src, mirror, dest)
        assert (dest / "bg/one.png").read_bytes() == image
        assert (dest / "README").read_bytes() == b"not a pointer\n"
        assert lfs.requests[0]["objects"] == [{"oid": oid, "size": len(image)}]
        assert (tmp / "cache/sources/lfs" / oid).exists()
    finally:
        lfs.close()
