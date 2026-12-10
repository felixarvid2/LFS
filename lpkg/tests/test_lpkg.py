import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lpkg  # noqa: E402


def make_source(tmp: Path, name: str, version: str, files: dict[str, str]) -> Path:
    """Create a source tarball <name>-<version>.tar.gz with the given files."""
    out = tmp / f"{name}-{version}.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        for path, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f"{name}-{version}/{path}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return out


def write_recipe(tmp: Path, name: str, version: str, source: Path | None,
                 script: str, extra: str = "", sha: str | None = None) -> Path:
    d = tmp / "recipes" / name
    d.mkdir(parents=True, exist_ok=True)
    src = ""
    if source is not None:
        digest = lpkg.sha256_file(source) if sha is None else sha
        src = f'[[source]]\nurl = "{source.as_uri()}"\nsha256 = "{digest}"\n'
    (d / "recipe.toml").write_text(
        f'[package]\nname = "{name}"\nversion = "{version}"\ndescription = "test"\n\n'
        f"{src}\n{extra}\n[build]\nscript = '''\n{script}\n'''\n")
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    args = ["--root", str(root), "--cache", str(tmp_path / "cache"),
            "--recipes", str(tmp_path / "recipes")]
    return tmp_path, root, args


HELLO_SCRIPT = """
install -Dm755 hello "$PKG/usr/bin/hello"
install -Dm644 hello.conf "$PKG/etc/hello.conf"
"""


def test_build_install_query_remove(env, capsys):
    tmp, root, args = env
    src = make_source(tmp, "hello", "1.0", {"hello": "#!/bin/sh\necho hi\n", "hello.conf": "a=1\n"})
    write_recipe(tmp, "hello", "1.0", src, HELLO_SCRIPT)

    assert lpkg.main(args + ["install", "hello"]) == 0
    assert (root / "usr/bin/hello").read_text().startswith("#!/bin/sh")
    assert (root / "usr/bin/hello").stat().st_mode & 0o111

    capsys.readouterr()
    assert lpkg.main(args + ["--json", "files", "hello"]) == 0
    assert json.loads(capsys.readouterr().out) == ["/etc/hello.conf", "/usr/bin/hello"]

    assert lpkg.main(args + ["owner", "usr/bin/hello"]) == 0
    assert capsys.readouterr().out.strip() == "hello"
    # An absolute path means the same file inside --root ...
    assert lpkg.main(args + ["owner", "/usr/bin/hello"]) == 0
    assert capsys.readouterr().out.strip() == "hello"
    # ... and so does the real path of the file in the staging root.
    assert lpkg.main(args + ["owner", str(root / "usr/bin/hello")]) == 0
    assert capsys.readouterr().out.strip() == "hello"

    assert lpkg.main(args + ["remove", "hello"]) == 0
    assert not (root / "usr/bin/hello").exists()
    assert not (root / "usr").exists()  # empty dirs pruned


def test_upgrade_removes_stale_files_and_keeps_modified_config(env):
    tmp, root, args = env
    src1 = make_source(tmp, "hello", "1.0", {"hello": "v1", "old": "x", "hello.conf": "a=1\n"})
    write_recipe(tmp, "hello", "1.0", src1,
                 HELLO_SCRIPT + 'install -Dm644 old "$PKG/usr/share/hello/old"')
    assert lpkg.main(args + ["install", "hello"]) == 0
    (root / "etc/hello.conf").write_text("a=custom\n")

    src2 = make_source(tmp, "hello", "2.0", {"hello": "v2", "hello.conf": "a=2\n"})
    write_recipe(tmp, "hello", "2.0", src2, HELLO_SCRIPT)
    assert lpkg.main(args + ["install", "hello"]) == 0

    assert (root / "usr/bin/hello").read_text() == "v2"
    assert not (root / "usr/share/hello/old").exists()
    assert (root / "etc/hello.conf").read_text() == "a=custom\n"
    assert (root / "etc/hello.conf.lpkg-new").read_text() == "a=2\n"


def test_unmodified_config_is_updated(env):
    tmp, root, args = env
    write_recipe(tmp, "hello", "1.0",
                 make_source(tmp, "hello", "1.0", {"hello": "v1", "hello.conf": "a=1\n"}), HELLO_SCRIPT)
    assert lpkg.main(args + ["install", "hello"]) == 0
    write_recipe(tmp, "hello", "2.0",
                 make_source(tmp, "hello", "2.0", {"hello": "v2", "hello.conf": "a=2\n"}), HELLO_SCRIPT)
    assert lpkg.main(args + ["install", "hello"]) == 0
    assert (root / "etc/hello.conf").read_text() == "a=2\n"
    assert not (root / "etc/hello.conf.lpkg-new").exists()


def test_checksum_mismatch_and_missing_checksum(env, capsys):
    tmp, root, args = env
    src = make_source(tmp, "bad", "1.0", {"x": "y"})
    write_recipe(tmp, "bad", "1.0", src, "true", sha="0" * 64)
    assert lpkg.main(args + ["build", "bad"]) == 1
    assert "checksum mismatch" in capsys.readouterr().err

    write_recipe(tmp, "bad", "1.0", src, "true", sha="")
    assert lpkg.main(args + ["build", "bad"]) == 1
    assert "has no sha256" in capsys.readouterr().err


def test_file_conflict_and_dependencies(env, capsys):
    tmp, root, args = env
    write_recipe(tmp, "a", "1", None, 'install -Dm644 /dev/null "$PKG/usr/share/common"')
    write_recipe(tmp, "b", "1", None, 'install -Dm644 /dev/null "$PKG/usr/share/common"')
    assert lpkg.main(args + ["install", "a"]) == 0
    assert lpkg.main(args + ["install", "b"]) == 1
    assert "owned by a" in capsys.readouterr().err

    write_recipe(tmp, "c", "1", None, 'install -Dm644 /dev/null "$PKG/usr/share/c"',
                 extra='[depends]\nrun = ["a", "glibc"]\n')
    assert lpkg.main(args + ["install", "c"]) == 1
    assert "glibc" in capsys.readouterr().err
    assert lpkg.main(args + ["adopt", "glibc", "2.44"]) == 0
    assert lpkg.main(args + ["install", "c"]) == 0
    assert lpkg.main(args + ["remove", "a"]) == 1
    assert "needed by: c" in capsys.readouterr().err


def test_needs_rebuild_tracks_kernel_version(env, capsys):
    tmp, root, args = env
    assert lpkg.main(args + ["adopt", "linux", "6.18.67"]) == 0
    write_recipe(tmp, "mod", "1", None, 'install -Dm644 /dev/null "$PKG/usr/lib/modules/x.ko"',
                 extra='[depends]\nrebuild_with = ["linux"]\n')
    assert lpkg.main(args + ["install", "mod"]) == 0
    capsys.readouterr()
    assert lpkg.main(args + ["--json", "needs-rebuild"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert lpkg.main(args + ["adopt", "linux", "6.18.70"]) == 0
    capsys.readouterr()
    assert lpkg.main(args + ["--json", "needs-rebuild"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"package": "mod", "dependency": "linux", "built_against": "6.18.67", "installed": "6.18.70"}]


def test_rejects_unsafe_archive(env, capsys):
    tmp, root, args = env
    archive = tmp / "evil-1.tar.xz"
    with tarfile.open(archive, "w:xz") as tf:
        manifest = json.dumps({"name": "evil", "version": "1"}).encode()
        info = tarfile.TarInfo(lpkg.MANIFEST_NAME)
        info.size = len(manifest)
        tf.addfile(info, io.BytesIO(manifest))
        link = tarfile.TarInfo("usr/x")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc"
        tf.addfile(link)
        f = tarfile.TarInfo("usr/x/passwd")
        tf.addfile(f, io.BytesIO(b""))
    assert lpkg.main(args + ["install", str(archive)]) == 1
    assert "inside a symlink" in capsys.readouterr().err


def test_failed_build_reports_error(env, capsys):
    tmp, root, args = env
    write_recipe(tmp, "broken", "1", None, "exit 3")
    assert lpkg.main(args + ["build", "broken"]) == 1
    assert "failed (exit 3)" in capsys.readouterr().err


def test_extra_unextracted_source_lies_next_to_build_dir(env):
    tmp, root, args = env
    src = make_source(tmp, "p", "1", {"file": "old\n"})
    patch = tmp / "fix.patch"
    patch.write_text("new\n")
    d = write_recipe(tmp, "p", "1", src, 'cp "$SRC/fix.patch" file\ninstall -Dm644 file "$PKG/usr/share/p/file"')
    text = (d / "recipe.toml").read_text().replace(
        "[build]", f'[[source]]\nurl = "{patch.as_uri()}"\nsha256 = "{lpkg.sha256_file(patch)}"\nextract = false\n\n[build]')
    (d / "recipe.toml").write_text(text)
    assert lpkg.main(args + ["install", "p"]) == 0
    assert (root / "usr/share/p/file").read_text() == "new\n"


def test_download_error_is_reported(env, capsys):
    tmp, root, args = env
    write_recipe(tmp, "gone", "1", tmp / "missing.tar.gz", "true", sha="0" * 64)
    assert lpkg.main(args + ["fetch", "gone"]) == 1
    assert "download of" in capsys.readouterr().err


def fake_snapshot_tool(tmp: Path, check_rc: int = 0, create_rc: int = 0) -> tuple[Path, Path]:
    calls = tmp / "calls.txt"
    tool = tmp / "ai-snapshot"
    tool.write_text(f"""#!/bin/sh
echo "$@" >> {calls}
case "$1" in
  check) [ {check_rc} -eq 0 ] || echo "/ is not on btrfs" >&2; exit {check_rc} ;;
  create) [ {create_rc} -eq 0 ] && echo 20261210-120000 || echo "btrfs failed" >&2; exit {create_rc} ;;
esac
""")
    tool.chmod(0o755)
    return tool, calls


def test_snapshot_before_changes_to_the_real_root(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LPKG_SNAPSHOT", raising=False)
    tool, calls = fake_snapshot_tool(tmp_path)
    # Only the real root gets a snapshot; staging roots never do.
    assert lpkg.snapshot_before(tmp_path, "install x-1", tool=str(tool)) is None
    assert not calls.exists()
    assert lpkg.snapshot_before(Path("/"), "install x-1", tool=str(tool)) == "20261210-120000"
    assert calls.read_text().splitlines() == ["check", "create --by lpkg lpkg install x-1"]
    assert "ai-snapshot rollback 20261210-120000" in capsys.readouterr().err
    # Turned off by the flag or the environment.
    assert lpkg.snapshot_before(Path("/"), "install x-1", enabled=False, tool=str(tool)) is None
    monkeypatch.setenv("LPKG_SNAPSHOT", "0")
    assert lpkg.snapshot_before(Path("/"), "install x-1", tool=str(tool)) is None
    assert len(calls.read_text().splitlines()) == 2


def test_snapshot_skipped_without_layout_and_refused_on_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LPKG_SNAPSHOT", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert lpkg.snapshot_before(Path("/"), "install x-1") is None
    assert "ai-snapshot is not installed" in capsys.readouterr().err

    tool, _ = fake_snapshot_tool(tmp_path, check_rc=1)
    assert lpkg.snapshot_before(Path("/"), "install x-1", tool=str(tool)) is None
    assert "/ is not on btrfs" in capsys.readouterr().err

    tool, _ = fake_snapshot_tool(tmp_path, create_rc=1)
    with pytest.raises(lpkg.LpkgError, match="btrfs failed.*--no-snapshot"):
        lpkg.snapshot_before(Path("/"), "install x-1", tool=str(tool))


def test_install_into_staging_root_takes_no_snapshot(env, capsys):
    # The env fixture uses a temporary root, so install must not even look
    # for ai-snapshot.
    tmp, root, args = env
    write_recipe(tmp, "plain", "1.0", None, 'install -Dm644 /dev/null "$PKG/usr/share/plain"')
    assert lpkg.main(args + ["install", "plain"]) == 0
    assert lpkg.main(args + ["remove", "plain"]) == 0
    assert "snapshot" not in capsys.readouterr().err
