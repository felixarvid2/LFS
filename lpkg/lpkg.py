#!/usr/bin/env python3
"""lpkg - a small source-based package manager for an LFS system.

Recipes are TOML files (recipes/<name>/recipe.toml). A build downloads and
verifies the sources, runs the recipe's build script with DESTDIR=$PKG, and
packs the staging tree into a tarball. Installing extracts that tarball into
the root file system and records every file in an SQLite database, so that
packages can be listed, queried, upgraded and removed cleanly.

Only the Python standard library is used (Python >= 3.12), so lpkg works on a
bare LFS system.
"""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.1.0"

DEFAULT_ROOT = "/"
DEFAULT_DB = "/var/lib/lpkg/db.sqlite"
DEFAULT_CACHE = "/var/cache/lpkg"
DEFAULT_RECIPES = "/usr/src/ai-native-lfs/recipes"


def default_recipes() -> str:
    """LPKG_RECIPES, else the recipes next to this file in the repository
    (/usr/bin/lpkg is a symlink to it), else DEFAULT_RECIPES. sudo drops
    LPKG_RECIPES from the environment, so `sudo lpkg …` relies on this."""
    if os.environ.get("LPKG_RECIPES"):
        return os.environ["LPKG_RECIPES"]
    beside = Path(__file__).resolve().parent.parent / "recipes"
    return str(beside) if beside.is_dir() else DEFAULT_RECIPES

MANIFEST_NAME = ".LPKG-MANIFEST.json"
# Files under these prefixes are treated as configuration: on removal or
# upgrade they are kept when the administrator has modified them.
CONFIG_PREFIXES = ("etc/",)


class LpkgError(Exception):
    """An error that should be reported to the user without a traceback."""


# --------------------------------------------------------------------------
# Recipes
# --------------------------------------------------------------------------


@dataclass
class Source:
    url: str
    sha256: str
    filename: str
    extract: bool = True
    # Git sources: `url` is the repository, `commit` a full commit id. The
    # commit id is the integrity check; `filename` is the checkout directory.
    commit: str = ""
    lfs: bool = False
    submodules: bool = False

    @property
    def is_git(self) -> bool:
        return bool(self.commit)


COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


@dataclass
class Recipe:
    name: str
    version: str
    description: str
    path: Path
    sources: list[Source]
    build_script: str
    build_depends: list[str] = field(default_factory=list)
    run_depends: list[str] = field(default_factory=list)
    rebuild_with: list[str] = field(default_factory=list)
    post_install: str = ""
    pre_remove: str = ""

    @property
    def full_name(self) -> str:
        return f"{self.name}-{self.version}"


def _expand(value: str, name: str, version: str) -> str:
    return value.replace("{name}", name).replace("{version}", version)


def load_recipe(ref: str, recipes_dir: Path) -> Recipe:
    """Load a recipe by name (from recipes_dir) or by path to a directory/file."""
    candidate = Path(ref)
    if candidate.is_file():
        recipe_file = candidate
    elif candidate.is_dir() and (candidate / "recipe.toml").is_file():
        recipe_file = candidate / "recipe.toml"
    elif (recipes_dir / ref / "recipe.toml").is_file():
        recipe_file = recipes_dir / ref / "recipe.toml"
    else:
        raise LpkgError(f"no recipe found for '{ref}' (looked in {recipes_dir})")

    try:
        data = tomllib.loads(recipe_file.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise LpkgError(f"{recipe_file}: invalid TOML: {exc}") from exc

    pkg = data.get("package", {})
    name = pkg.get("name")
    version = pkg.get("version")
    if not name or not version:
        raise LpkgError(f"{recipe_file}: [package] needs 'name' and 'version'")
    if "/" in name or name.startswith("."):
        raise LpkgError(f"{recipe_file}: invalid package name '{name}'")

    sources = []
    for i, src in enumerate(data.get("source", [])):
        if "git" in src:
            url = _expand(src["git"], name, version)
            commit = str(src.get("commit", "")).lower()
            if not COMMIT_RE.match(commit):
                raise LpkgError(f"{recipe_file}: source #{i + 1} ({url}) needs "
                                f"'commit' = a full 40-character commit id")
            dirname = _expand(src.get("filename", ""), name, version) \
                or Path(urllib.parse.urlparse(url).path).name.removesuffix(".git")
            if not dirname or "/" in dirname or dirname.startswith("."):
                raise LpkgError(f"{recipe_file}: cannot derive directory name from {url}")
            sources.append(Source(url=url, sha256="", filename=dirname, extract=False,
                                  commit=commit, lfs=bool(src.get("lfs", False)),
                                  submodules=bool(src.get("submodules", False))))
            continue
        url = src.get("url")
        sha = src.get("sha256", "")
        if not url:
            raise LpkgError(f"{recipe_file}: source #{i + 1} has no url")
        url = _expand(url, name, version)
        filename = _expand(src.get("filename", ""), name, version) \
            or Path(urllib.parse.urlparse(url).path).name
        if not filename or "/" in filename:
            raise LpkgError(f"{recipe_file}: cannot derive file name from {url}")
        sources.append(Source(url=url, sha256=sha.lower(), filename=filename,
                              extract=src.get("extract", True)))

    build = data.get("build", {})
    script = build.get("script", "")
    if not script.strip():
        raise LpkgError(f"{recipe_file}: [build] needs a 'script'")

    deps = data.get("depends", {})
    hooks = data.get("hooks", {})
    return Recipe(
        name=name,
        version=version,
        description=pkg.get("description", ""),
        path=recipe_file.parent,
        sources=sources,
        build_script=script,
        build_depends=list(deps.get("build", [])),
        run_depends=list(deps.get("run", [])),
        rebuild_with=list(deps.get("rebuild_with", [])),
        post_install=hooks.get("post_install", ""),
        pre_remove=hooks.get("pre_remove", ""),
    )


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS packages (
    name         TEXT PRIMARY KEY,
    version      TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    installed_at TEXT NOT NULL,
    adopted      INTEGER NOT NULL DEFAULT 0,
    run_depends  TEXT NOT NULL DEFAULT '[]',
    rebuild_with TEXT NOT NULL DEFAULT '{}',
    pre_remove   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS files (
    path      TEXT PRIMARY KEY,
    package   TEXT NOT NULL REFERENCES packages(name) ON DELETE CASCADE,
    sha256    TEXT,
    is_config INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS files_by_package ON files(package);
"""


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def package(self, name: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM packages WHERE name = ?", (name,)).fetchone()

    def packages(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM packages ORDER BY name").fetchall()

    def files(self, name: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM files WHERE package = ? ORDER BY path", (name,)).fetchall()

    def owner(self, relpath: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM files WHERE path = ?", (relpath,)).fetchone()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def log(msg: str) -> None:
    print(f"lpkg: {msg}", file=sys.stderr)


def rel(path: str) -> str:
    """Normalise a package-relative path ('./usr/bin/x' -> 'usr/bin/x')."""
    return os.path.normpath(path).lstrip("/").removeprefix("./")


def is_config(relpath: str) -> bool:
    return relpath.startswith(CONFIG_PREFIXES)


def run_hook(script: str, root: Path, env_extra: dict[str, str]) -> None:
    if not script.strip():
        return
    env = os.environ.copy()
    env.update(env_extra)
    env["LPKG_ROOT"] = str(root)
    subprocess.run(["bash", "-euo", "pipefail", "-c", script], check=True, env=env)


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------


@dataclass
class Context:
    root: Path
    db_path: Path
    cache: Path
    recipes: Path

    @property
    def sources_dir(self) -> Path:
        return self.cache / "sources"

    @property
    def packages_dir(self) -> Path:
        return self.cache / "packages"

    def db(self) -> Database:
        return Database(self.db_path)


# --------------------------------------------------------------------------
# Fetch & build
# --------------------------------------------------------------------------


def _git(*args: str, cwd: Path | None = None) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    # Never let a smudge filter (git-lfs) run: LFS objects are fetched and
    # verified by lpkg itself, see _lfs_fetch.
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    proc = subprocess.run(["git", *args], cwd=cwd, env=env, text=True,
                          capture_output=True)
    if proc.returncode != 0:
        raise LpkgError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def _mirror_path(ctx: Context, src: Source) -> Path:
    key = re.sub(r"[^A-Za-z0-9._-]+", "_", src.url.split("://", 1)[-1]).strip("_")
    return ctx.sources_dir / "git" / f"{key}.git"


def _git_mirror(ctx: Context, src: Source) -> Path:
    """Bare clone of the repository in the cache, containing src.commit."""
    mirror = _mirror_path(ctx, src)
    if not mirror.exists():
        log(f"cloning {src.url}")
        mirror.parent.mkdir(parents=True, exist_ok=True)
        tmp = mirror.with_name(mirror.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        _git("clone", "--quiet", "--bare", src.url, str(tmp))
        tmp.rename(mirror)

    def has_commit() -> bool:
        return subprocess.run(["git", "cat-file", "-e", f"{src.commit}^{{commit}}"],
                              cwd=mirror, capture_output=True).returncode == 0

    if not has_commit():
        log(f"fetching {src.commit[:12]} from {src.url}")
        try:
            _git("fetch", "--quiet", src.url, src.commit, cwd=mirror)
        except LpkgError:
            _git("fetch", "--quiet", src.url, "+refs/heads/*:refs/heads/*",
                 "+refs/tags/*:refs/tags/*", cwd=mirror)
    if not has_commit():
        raise LpkgError(f"{src.url}: commit {src.commit} not found")
    return mirror


LFS_POINTER_RE = re.compile(
    rb"^version https://git-lfs\.github\.com/spec/v1\n"
    rb"oid sha256:([0-9a-f]{64})\nsize (\d+)\n$")


def _lfs_fetch(ctx: Context, src: Source, checkout: Path) -> int:
    """Replace git-lfs pointer files in a checkout by their objects.

    Objects come from the repository's LFS batch API and are cached by oid.
    Each one is checked against its sha256 oid and size, so an LFS object is
    as well pinned as the commit that names it.
    """
    tracked = _git("ls-files", "-z", cwd=checkout).split("\0")
    pointers: dict[str, list[tuple[Path, int]]] = {}
    for relpath in filter(None, tracked):
        path = checkout / relpath
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024:
            continue
        m = LFS_POINTER_RE.match(path.read_bytes())
        if m:
            pointers.setdefault(m.group(1).decode(), []).append((path, int(m.group(2))))
    if not pointers:
        return 0

    store = ctx.sources_dir / "lfs"
    store.mkdir(parents=True, exist_ok=True)
    missing = {oid: files[0][1] for oid, files in pointers.items()
               if not (store / oid).exists()}
    if missing:
        base = src.url.removesuffix("/").removesuffix(".git")
        request = urllib.request.Request(
            f"{base}.git/info/lfs/objects/batch",
            data=json.dumps({"operation": "download", "transfers": ["basic"],
                             "objects": [{"oid": o, "size": n} for o, n in missing.items()]}
                            ).encode(),
            headers={"Accept": "application/vnd.git-lfs+json",
                     "Content-Type": "application/vnd.git-lfs+json"})
        log(f"downloading {len(missing)} git-lfs objects for {src.filename}")
        try:
            with urllib.request.urlopen(request, timeout=60) as resp:
                batch = json.load(resp)
            for obj in batch.get("objects", []):
                oid = obj["oid"]
                if "error" in obj or oid not in missing:
                    raise LpkgError(f"git-lfs object {oid}: {obj.get('error')}")
                action = obj["actions"]["download"]
                req = urllib.request.Request(action["href"], headers=action.get("header", {}))
                tmp = store / f"{oid}.part"
                h = hashlib.sha256()
                with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as out:
                    for chunk in iter(lambda: resp.read(1 << 20), b""):
                        h.update(chunk)
                        out.write(chunk)
                if h.hexdigest() != oid or tmp.stat().st_size != missing[oid]:
                    tmp.unlink()
                    raise LpkgError(f"git-lfs object {oid}: checksum or size mismatch")
                tmp.rename(store / oid)
        except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
            raise LpkgError(f"git-lfs download for {src.url} failed: {exc}") from exc
    for oid, files in pointers.items():
        for path, _size in files:
            shutil.copyfile(store / oid, path)
    return sum(len(f) for f in pointers.values())


def _git_checkout(ctx: Context, src: Source, mirror: Path, dest: Path) -> None:
    _git("clone", "--quiet", "--no-checkout", str(mirror), str(dest))
    _git("checkout", "--quiet", "--detach", src.commit, cwd=dest)
    head = _git("rev-parse", "HEAD", cwd=dest)
    if head != src.commit:
        raise LpkgError(f"{src.url}: checked out {head}, expected {src.commit}")
    # Build scripts and submodules expect the real upstream as origin.
    _git("remote", "set-url", "origin", src.url, cwd=dest)
    if src.submodules:
        _git("submodule", "update", "--quiet", "--init", "--recursive", cwd=dest)
    if src.lfs:
        _lfs_fetch(ctx, src, dest)


def fetch(ctx: Context, recipe: Recipe, allow_unverified: bool = False) -> list[Path]:
    ctx.sources_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for src in recipe.sources:
        if src.is_git:
            paths.append(_git_mirror(ctx, src))
            continue
        dest = ctx.sources_dir / src.filename
        if not dest.exists():
            log(f"downloading {src.url}")
            tmp = dest.with_suffix(dest.suffix + ".part")
            try:
                # some servers (es.net) refuse Python's own User-Agent
                req = urllib.request.Request(src.url, headers={"User-Agent": f"lpkg/{VERSION}"})
                with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as out:
                    shutil.copyfileobj(resp, out)
            except (urllib.error.URLError, OSError) as exc:
                tmp.unlink(missing_ok=True)
                raise LpkgError(f"download of {src.url} failed: {exc}") from exc
            tmp.rename(dest)
        actual = sha256_file(dest)
        if not src.sha256:
            if not allow_unverified:
                raise LpkgError(
                    f"{src.filename}: recipe has no sha256. Verify the file against "
                    f"upstream and add:\n    sha256 = \"{actual}\"")
            log(f"WARNING: {src.filename} is unverified (sha256 {actual})")
        elif actual != src.sha256:
            raise LpkgError(
                f"{src.filename}: checksum mismatch\n  expected {src.sha256}\n  got      {actual}\n"
                f"Delete {dest} and try again if the download was corrupted.")
        paths.append(dest)
    return paths


def _extract_source(archive: Path, dest: Path) -> None:
    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tf:
            tf.extractall(dest, filter="data")
    else:
        shutil.copy2(archive, dest)


def build(ctx: Context, recipe: Recipe, keep_work: bool = False,
          allow_unverified: bool = False, jobs: int | None = None) -> Path:
    db = ctx.db()
    missing = [d for d in recipe.build_depends if db.package(d) is None]
    if missing:
        log(f"WARNING: build dependencies not registered: {', '.join(missing)} "
            f"(install them or register with 'lpkg adopt')")

    source_paths = fetch(ctx, recipe, allow_unverified)
    ctx.packages_dir.mkdir(parents=True, exist_ok=True)
    # Not /tmp: it is in memory, and a kernel build writes several GB.
    work = Path(tempfile.mkdtemp(prefix=f"lpkg-{recipe.full_name}-",
                                 dir=os.environ.get("TMPDIR", "/var/tmp")))
    try:
        src_dir = work / "src"
        pkg_dir = work / "pkg"
        src_dir.mkdir()
        pkg_dir.mkdir()
        for src, path in zip(recipe.sources, source_paths):
            if src.is_git:
                _git_checkout(ctx, src, path, src_dir / src.filename)
            elif src.extract:
                _extract_source(path, src_dir)
            else:
                shutil.copy2(path, src_dir / src.filename)

        # Run the script in the single top-level directory if there is one
        # (non-extracted files such as patches lie next to it in $SRC).
        dirs = [p for p in src_dir.iterdir() if p.is_dir()]
        build_dir = dirs[0] if len(dirs) == 1 else src_dir

        env = os.environ.copy()
        env.update({
            "NAME": recipe.name,
            "VERSION": recipe.version,
            "PKG": str(pkg_dir),
            "SRC": str(src_dir),
            "SOURCES": str(ctx.sources_dir),
            "RECIPE_DIR": str(recipe.path.resolve()),
            "MAKEFLAGS": env.get("MAKEFLAGS", f"-j{jobs or os.cpu_count() or 1}"),
        })
        log(f"building {recipe.full_name} in {build_dir}")
        try:
            subprocess.run(["bash", "-euo", "pipefail", "-c", recipe.build_script],
                           cwd=build_dir, env=env, check=True)
        except subprocess.CalledProcessError as exc:
            keep_work = True
            raise LpkgError(f"build of {recipe.full_name} failed (exit {exc.returncode}); "
                            f"work directory kept at {work}") from exc

        # A build script that installed nothing (pip that found the module
        # already on the host, a forgotten DESTDIR) is an error, except in a
        # metapackage, whose script is only `true`.
        if not any(pkg_dir.iterdir()) and recipe.build_script.strip() not in ("", "true", ":"):
            keep_work = True
            raise LpkgError(f"build of {recipe.full_name} installed nothing into $PKG; "
                            f"work directory kept at {work}")

        installed = {r["name"]: r["version"] for r in db.packages()}
        manifest = {
            "name": recipe.name,
            "version": recipe.version,
            "description": recipe.description,
            "run_depends": recipe.run_depends,
            # Versions of the packages this one must be rebuilt with (e.g. kernel
            # modules against 'linux'), recorded at build time.
            "rebuild_with": {d: installed.get(d) for d in recipe.rebuild_with},
            "post_install": recipe.post_install,
            "pre_remove": recipe.pre_remove,
            "built_at": now(),
            "lpkg_version": VERSION,
        }
        (pkg_dir / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2))

        out = ctx.packages_dir / f"{recipe.full_name}.tar.xz"

        def as_root(info: tarfile.TarInfo) -> tarfile.TarInfo:
            # Everything is owned by root. A setgid file would become setgid
            # root, which it never was meant to be (wall is setgid tty): drop
            # the bit, and let the recipe's post_install set the group.
            if info.isfile() and info.mode & stat.S_ISGID and info.gid != 0:
                log(f"{info.name}: setgid bit dropped (group {info.gname or info.gid}); "
                    "restore it in post_install")
                info.mode &= ~stat.S_ISGID
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            return info

        with tarfile.open(out, "w:xz") as tf:
            for child in sorted(pkg_dir.iterdir()):
                tf.add(child, arcname=child.name, filter=as_root)
        log(f"created {out}")
        return out
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# Install / remove
# --------------------------------------------------------------------------


def install(ctx: Context, archive: Path, force: bool = False) -> str:
    db = ctx.db()
    with tarfile.open(archive) as tf:
        try:
            manifest = json.load(tf.extractfile(MANIFEST_NAME))
        except KeyError as exc:
            raise LpkgError(f"{archive}: not an lpkg package (no manifest)") from exc
        name, version = manifest["name"], manifest["version"]

        missing = [d for d in manifest.get("run_depends", []) if db.package(d) is None]
        if missing and not force:
            raise LpkgError(f"{name}: missing runtime dependencies: {', '.join(missing)}")

        members = [m for m in tf.getmembers() if rel(m.name) not in (MANIFEST_NAME, ".")]
        for m in members:
            names = [m.name] + ([m.linkname] if m.islnk() else [])
            if any(rel(n) == ".." or rel(n).startswith("../") for n in names):
                raise LpkgError(f"{archive}: unsafe path in package: {m.name}")
            if not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
                raise LpkgError(f"{archive}: unsupported file type in package: {m.name}")
        # A member must not be written through a symlink shipped in the same
        # package (it could point outside the root).
        symlinks = {rel(m.name) for m in members if m.issym()}
        for m in members:
            parts = rel(m.name).split("/")
            if any("/".join(parts[:i]) in symlinks for i in range(1, len(parts))):
                raise LpkgError(f"{archive}: {m.name} is inside a symlink in the package")
        new_files = {rel(m.name): m for m in members if not m.isdir()}

        # Refuse to overwrite files owned by another package.
        conflicts = []
        for path in new_files:
            row = db.owner(path)
            if row is not None and row["package"] != name:
                conflicts.append(f"{path} (owned by {row['package']})")
        if conflicts and not force:
            raise LpkgError(f"{name}: file conflicts:\n  " + "\n  ".join(conflicts))

        old = db.package(name)
        old_files = {r["path"]: r for r in db.files(name)} if old else {}

        # Keep modified config files.
        skip = set()
        kept: dict[str, str] = {}
        for path in new_files:
            target = ctx.root / path
            if is_config(path) and target.is_file() and not target.is_symlink():
                prev = old_files.get(path)
                member = new_files[path]
                if prev is None and member.isfile() and \
                        sha256_file(target) == _member_sha256(tf, member):
                    continue  # the same file (e.g. over an adopted package): take it over
                if prev is None or sha256_file(target) != prev["sha256"]:
                    skip.add(path)
                    new_path = Path(str(target) + ".lpkg-new")
                    data = tf.extractfile(member)
                    if data is not None:
                        content = data.read()
                        new_path.write_bytes(content)
                        # Record the package's version, not yours: so the
                        # next upgrade still sees yours as modified.
                        kept[path] = hashlib.sha256(content).hexdigest()
                        log(f"kept modified {target}; new version saved as {new_path}")

        to_extract = [m for m in members if rel(m.name) not in skip]
        extract_atomically(tf, ctx.root, to_extract)

    with db.conn:
        db.conn.execute(
            "INSERT OR REPLACE INTO packages (name, version, description, installed_at, adopted, "
            "run_depends, rebuild_with, pre_remove) VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
            (name, version, manifest.get("description", ""), now(),
             json.dumps(manifest.get("run_depends", [])),
             json.dumps(manifest.get("rebuild_with", {})),
             manifest.get("pre_remove", "")))
        db.conn.execute("DELETE FROM files WHERE package = ?", (name,))
        for path, member in new_files.items():
            target = ctx.root / path
            if path in kept:
                digest = kept[path]
            else:
                digest = sha256_file(target) if member.isfile() and target.is_file() else None
            db.conn.execute(
                "INSERT OR REPLACE INTO files (path, package, sha256, is_config) VALUES (?, ?, ?, ?)",
                (path, name, digest, int(is_config(path))))

    # Remove files that belonged to the old version but not the new one.
    for path, row in old_files.items():
        if path not in new_files:
            _remove_file(ctx.root, path, row)

    run_hook(manifest.get("post_install", ""), ctx.root,
             {"NAME": name, "VERSION": version})
    action = f"upgraded {old['version']} -> {version}" if old else f"installed {version}"
    log(f"{name}: {action}")
    return name


def _member_sha256(tf: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    h = hashlib.sha256()
    data = tf.extractfile(member)
    if data is not None:
        for chunk in iter(lambda: data.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_atomically(tf: tarfile.TarFile, root: Path, members: list[tarfile.TarInfo]) -> None:
    """Unpack so that no file is ever half-written or missing: each file,
    symlink and hard link is written under a temporary name in its directory
    and renamed over the old one. Programs that have the old version open, or
    mapped (libcrypto.so for sshd during an OpenSSL update), keep the old
    inode instead of seeing it truncated under them, which would crash them
    with SIGBUS. Hard links come last, so they point at the new files.

    Paths were validated by the caller. 'fully_trusted' keeps ownership,
    setuid bits (needed by e.g. sudo) and absolute symlink targets, which
    packages legitimately ship."""
    # Existing directories keep their owner and mode (/etc/ssl/private may
    # be 0700 on purpose); only missing ones are created.
    dirs = [m for m in members if m.isdir() and not (root / rel(m.name)).is_dir()]
    others = sorted((m for m in members if not m.isdir()), key=lambda m: m.islnk())
    tf.extractall(root, members=dirs, filter="fully_trusted")
    for m in others:
        path = rel(m.name)
        parent, base = os.path.split(path)
        tag = hashlib.sha256(path.encode()).hexdigest()[:12]
        staged = copy.copy(m)
        staged.name = os.path.join(parent, f".lpkg-tmp-{os.getpid()}-{tag}")
        tmp = root / staged.name
        try:
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            tf.extract(staged, root, filter="fully_trusted")
            os.replace(tmp, root / path)
        except BaseException:
            if tmp.exists() or tmp.is_symlink():
                tmp.unlink()
            raise


def _remove_file(root: Path, path: str, row: sqlite3.Row) -> None:
    target = root / path
    if not (target.exists() or target.is_symlink()):
        return
    if row["is_config"] and target.is_file() and not target.is_symlink() \
            and row["sha256"] and sha256_file(target) != row["sha256"]:
        log(f"kept modified config file {target}")
        return
    target.unlink()
    # Prune now-empty parent directories (never the root itself).
    parent = target.parent
    while parent != root and parent.is_dir():
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def snapshot_before(root: Path, what: str, enabled: bool = True,
                    tool: str | None = None) -> str | None:
    """Take a btrfs snapshot of / before lpkg changes it, with ai-snapshot
    (from the agent, docs/agent.md#snapshots). Returns the snapshot id.

    Skipped for any other root (test and staging roots), with --no-snapshot
    or LPKG_SNAPSHOT=0, when ai-snapshot is not installed (e.g. early in the
    LFS build) and when / is not on the btrfs layout. If the layout is right
    but the snapshot fails, the change is refused: install with
    --no-snapshot to go ahead anyway."""
    if root.resolve() != Path("/"):
        return None
    if not enabled or os.environ.get("LPKG_SNAPSHOT", "1") == "0":
        log("no snapshot (turned off)")
        return None
    tool = tool or shutil.which("ai-snapshot")
    if tool is None:
        log("no snapshot: ai-snapshot is not installed")
        return None
    check = subprocess.run([tool, "check"], capture_output=True, text=True)
    if check.returncode != 0:
        log(f"no snapshot: {check.stderr.strip() or 'ai-snapshot check failed'}")
        return None
    out = subprocess.run([tool, "create", "--by", "lpkg", f"lpkg {what}"],
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise LpkgError(f"snapshot before {what} failed: {out.stderr.strip()} "
                        "(use --no-snapshot to go ahead without one)")
    snap = out.stdout.strip()
    log(f"snapshot {snap} taken; undo with: ai-snapshot rollback {snap}")
    return snap


def remove(ctx: Context, name: str, force: bool = False) -> None:
    db = ctx.db()
    pkg = db.package(name)
    if pkg is None:
        raise LpkgError(f"{name} is not installed")
    dependents = [p["name"] for p in db.packages()
                  if name in json.loads(p["run_depends"])]
    if dependents and not force:
        raise LpkgError(f"{name} is needed by: {', '.join(dependents)}")
    run_hook(pkg["pre_remove"], ctx.root, {"NAME": name, "VERSION": pkg["version"]})
    for row in db.files(name):
        _remove_file(ctx.root, row["path"], row)
    with db.conn:
        db.conn.execute("DELETE FROM files WHERE package = ?", (name,))
        db.conn.execute("DELETE FROM packages WHERE name = ?", (name,))
    log(f"{name}: removed")


def adopt(ctx: Context, name: str, version: str, description: str = "") -> None:
    """Register a package installed by hand (e.g. the LFS base system)."""
    db = ctx.db()
    old = db.package(name)
    if old is not None and not old["adopted"]:
        raise LpkgError(f"{name} {old['version']} is installed from a recipe; adopting it would "
                        f"forget its files (lpkg remove {name} first if you built it by hand)")
    with db.conn:
        db.conn.execute(
            "INSERT OR REPLACE INTO packages (name, version, description, installed_at, adopted) "
            "VALUES (?, ?, ?, ?, 1)", (name, version, description, now()))
    log(f"{name}-{version} registered as installed (no file list)")


def needs_rebuild(ctx: Context) -> list[dict]:
    db = ctx.db()
    installed = {r["name"]: r["version"] for r in db.packages()}
    result = []
    for pkg in db.packages():
        for dep, built_against in json.loads(pkg["rebuild_with"]).items():
            current = installed.get(dep)
            if current != built_against:
                result.append({"package": pkg["name"], "dependency": dep,
                               "built_against": built_against, "installed": current})
    return result


# --------------------------------------------------------------------------
# Upgrade
# --------------------------------------------------------------------------


def version_key(version: str) -> tuple[int, ...]:
    """Numbers only, as the agent's health check compares them: "2.42.4" →
    (2, 42, 4). SQLite's tarball numbering "3530400" is read as 3.53.4."""
    if re.fullmatch(r"3\d{6}", version):
        return (3, int(version[1:3]), int(version[3:5]), int(version[5:]))
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _depends_on(recipe: Recipe) -> set[str]:
    return set(recipe.build_depends) | set(recipe.run_depends) | set(recipe.rebuild_with)


def upgrade_plan(ctx: Context, names: list[str] | None = None) -> list[dict]:
    """Installed packages (hand-built "adopted" ones too) whose recipe has a
    newer version, then the packages built against one of them (rebuild_with,
    e.g. nvidia-open against linux), in dependency order."""
    db = ctx.db()
    installed = {r["name"]: r for r in db.packages()}
    unknown = [n for n in names or [] if n not in installed]
    if unknown:
        raise LpkgError(f"not installed: {', '.join(unknown)} (lpkg install installs new packages)")
    plan: dict[str, dict] = {}
    for name in names or list(installed):
        try:
            recipe = load_recipe(name, ctx.recipes)
        except LpkgError:
            if names:
                raise LpkgError(f"{name}: no recipe in {ctx.recipes}") from None
            continue  # the LFS packages nobody wrote a recipe for
        old = installed[name]["version"]
        if version_key(recipe.version) > version_key(old):
            plan[name] = {"name": name, "installed": old, "version": recipe.version,
                          "reason": "newer recipe", "recipe": recipe}
        elif names:
            log(f"{name} {old} is up to date (recipe {recipe.version})")
    for name, row in installed.items():
        built_with = [d for d in json.loads(row["rebuild_with"]) if d in plan]
        if name in plan or not built_with:
            continue
        try:
            recipe = load_recipe(name, ctx.recipes)
        except LpkgError:
            log(f"WARNING: {name} is built against {', '.join(built_with)} but has no recipe: "
                "rebuild it by hand after the upgrade")
            continue
        plan[name] = {"name": name, "installed": row["version"], "version": recipe.version,
                      "reason": "rebuild with " + ", ".join(built_with), "recipe": recipe}

    # Dependencies first (Kahn's algorithm); a cycle is left in name order.
    order: list[dict] = []
    waiting = dict(sorted(plan.items()))
    while waiting:
        ready = [n for n, item in waiting.items()
                 if not (_depends_on(item["recipe"]) & (waiting.keys() - {n}))]
        for n in ready or list(waiting):
            order.append(waiting.pop(n))
    return order


def upgrade(ctx: Context, plan: list[dict], snapshot: bool = True) -> list[str]:
    """Build and install each package of the plan in turn: a dependent is
    built against what was just installed. One snapshot is taken before the
    first change; if a later step fails, the ones before it stay installed
    and the snapshot undoes them all."""
    done: list[str] = []
    snapshot_taken = False
    for n, item in enumerate(plan):
        installing = False
        try:
            archive = build(ctx, item["recipe"])
            if not snapshot_taken:
                snapshot_before(ctx.root, "upgrade " + " ".join(i["name"] for i in plan),
                                snapshot)
                snapshot_taken = True
            installing = True
            install(ctx, archive)
        except (LpkgError, subprocess.CalledProcessError) as exc:
            if isinstance(exc, subprocess.CalledProcessError):
                # install() ran the files in, then its post_install hook failed
                why = (f"its post_install hook failed with exit code {exc.returncode} "
                       f"({item['name']} {item['version']} is installed)" if installing
                       else f"a command failed with exit code {exc.returncode}")
                if installing:
                    done.append(item["name"])
            else:
                why = str(exc)
            parts = [f"upgrade stopped at {item['name']}: {why}"]
            before = [d for d in done if d != item["name"]]
            if before:
                parts.append(f"upgraded before it: {', '.join(before)}")
            left = [i["name"] for i in plan[n + 1:]]
            if left:
                parts.append(f"not done: {', '.join(left)}")
            err = LpkgError("; ".join(parts))
            err.done = done
            raise err from exc
        done.append(item["name"])
    return done


def restart_advice(root: Path, quiet: bool = False) -> None:
    """After changing the real root: which running programs still use the
    replaced files (ai-restarts, from the agent)."""
    tool = shutil.which("ai-restarts")
    if root.resolve() != Path("/") or tool is None:
        return
    out = subprocess.run([tool], capture_output=True, text=True)
    if out.returncode == 0 and out.stdout.strip():
        print(out.stdout.rstrip(), file=sys.stderr if quiet else sys.stdout)


# --------------------------------------------------------------------------
# Upstream versions
# --------------------------------------------------------------------------

# A tag or file name is a release when the version is only numbers: no rc,
# beta, alpha or dev. "R_2_11_0" is 2.11.0, "openssl-4.1.1" is 4.1.1.
TAG_RE = r"^(?:[A-Za-z][A-Za-z0-9]*[_-])?v?(\d+(?:[._]\d+)*)$"
PRERELEASE_RE = re.compile(r"(?i)(rc|alpha|beta|pre|dev|test)")
UPSTREAM_TIMEOUT = 30
UPSTREAM_MAX_INDEX = 4_000_000
FORGES = (r"^(https://github\.com/[^/]+/[^/]+?)(?:\.git)?(?:/|$)",
          r"^(https://gitlab\.[^/]+/(?:[^/-][^/]*/)+?[^/-][^/]*?)(?:\.git)?/-/",
          r"^(https://git\.sr\.ht/~[^/]+/[^/]+)")


def _upstream_spec(recipe: Recipe) -> dict:
    """Where to look: the recipe's [upstream] table, or derived from its
    first source. Keys: git (a repository whose tags are versions), index (a
    web page listing files or directories), crate, tag (regex with one group),
    ignore (regex for versions to skip), none (true: upstream has no
    releases to compare with, treat it like a local recipe)."""
    data = tomllib.loads((recipe.path / "recipe.toml").read_text())
    spec = dict(data.get("upstream", {}))
    if spec.get("none") is True:
        return {}
    raw = (data.get("source") or [{}])[0]
    url = raw.get("git") or raw.get("url", "")
    stem = url.rsplit("/", 1)[-1].split("{version}")[0] if "{version}" in url else ""
    if stem and "{version}" not in url.rsplit("/", 1)[0]:
        # name-1.2.3.tar.xz in a directory listing
        spec.setdefault("file", re.escape(stem) + r"(\d+(?:\.\d+)*)\.(?:tar(?:\.\w+)?|tgz|zip)")
    if spec.get("git") or spec.get("index") or spec.get("crate"):
        return spec
    if not url:
        return {}
    if raw.get("commit"):
        spec["git"] = url
        return spec
    m = re.match(r"^https://static\.crates\.io/crates/([^/]+)/", url)
    if m:
        spec["crate"] = m.group(1)
        return spec
    for pattern in FORGES:
        m = re.match(pattern, url)
        if m:
            spec["git"] = m.group(1)
            return spec
    if "file" in spec:
        spec["index"] = url.rsplit("/", 1)[0] + "/"
        return spec
    return {}


def _git_tags(url: str) -> list[str]:
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    proc = subprocess.run(["git", "ls-remote", "--tags", "--refs", url], capture_output=True,
                          text=True, timeout=UPSTREAM_TIMEOUT, env=env)
    if proc.returncode != 0:
        raise LpkgError(f"git ls-remote {url}: {proc.stderr.strip()[:200]}")
    return [line.split("refs/tags/", 1)[1] for line in proc.stdout.splitlines()
            if "refs/tags/" in line]


def _fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"lpkg/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT) as resp:
            return resp.read(UPSTREAM_MAX_INDEX).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        raise LpkgError(f"{url}: {getattr(exc, 'reason', exc)}") from None


def upstream_versions(spec: dict) -> list[str]:
    """Every release version upstream offers, by the spec."""
    if spec.get("crate"):
        data = json.loads(_fetch_text(f"https://crates.io/api/v1/crates/{spec['crate']}/versions"))
        found = [v["num"] for v in data.get("versions", []) if not v.get("yanked")]
        pattern = re.compile(r"^(\d+(?:\.\d+)*)$")
    elif spec.get("git"):
        found = _git_tags(spec["git"])
        pattern = re.compile(spec.get("tag", TAG_RE))
    elif spec.get("index"):
        found = re.findall(r"""href=["']([^"']+)["']""", _fetch_text(spec["index"]))
        # PyPI's links end in #sha256=…; a query string is not part of the name either
        found = [urllib.parse.unquote(re.split(r"[#?]", h)[0].rstrip("/").rsplit("/", 1)[-1])
                 for h in found]
        pattern = re.compile("^" + spec.get("file", r"(\d+(?:\.\d+)*)") + "$")
    else:
        return []
    ignore = re.compile(spec["ignore"]) if spec.get("ignore") else None
    versions = set()
    for item in found:
        m = pattern.match(item)
        if not m or PRERELEASE_RE.search(item.replace(m.group(1), "")):
            continue
        version = m.group(1).replace("_", ".")
        if ignore and ignore.search(version):
            continue
        versions.add(version)
    return sorted(versions, key=version_key)


def _series(version: str) -> tuple[int, ...] | None:
    """7.3 for 7.3.8, 1 for 1.4; none for a single number (llama.cpp's b13151)."""
    key = version_key(version)
    return key[:2] if len(key) > 2 else key[:1] if len(key) == 2 else None


def _same_key(v: str) -> tuple:
    """version_key without trailing zeros: 1.2 and 1.2.0 are the same release."""
    k = list(version_key(v))
    while k and k[-1] == 0:
        k.pop()
    return tuple(k)


def _reason(exc: BaseException) -> str:
    """An error from the network (git's stderr, an HTTP reason phrase) for
    the report the agent reads: one line, plain characters, short."""
    line = next((ln for ln in str(exc).splitlines() if ln.strip()), type(exc).__name__)
    return re.sub(r"[^A-Za-z0-9 .,:;/()_'=-]", "?", line.strip())[:160]


def check_upstream(recipe: Recipe) -> dict:
    """The recipe's version against the newest upstream release, and the
    newest in the same series (7.3.x for the kernel 7.3.8)."""
    out = {"name": recipe.name, "version": recipe.version}
    spec = _upstream_spec(recipe)
    if not spec:
        return out | {"status": "local"}    # built from this repository (cosmic-applet-ai)
    out["where"] = spec.get("git") or spec.get("index") or f"crates.io: {spec.get('crate')}"
    try:
        versions = upstream_versions(spec)
    except (LpkgError, subprocess.TimeoutExpired, ValueError) as exc:
        return out | {"status": "unknown", "reason": _reason(exc)}
    # 1.12.0-2 is the recipe's second release of upstream's 1.12.0.
    version = re.sub(r"(?<=\d)-\d+$", "", recipe.version)
    # Dates (20000512, an old tag) and version numbers are not comparable.
    dated = len(str((version_key(version) or (0,))[0])) >= 6
    versions = [v for v in versions if (len(str(version_key(v)[0])) >= 6) == dated]
    if not versions:
        return out | {"status": "unknown", "reason": "no release versions found upstream"}
    newest = versions[-1]
    series = _series(version)
    same = [v for v in versions if series and _series(v) == series]
    # A recipe written as the tag (llama.cpp's b13151): the same form upstream.
    m = re.match(r"([A-Za-z]+)\d", version)
    shown = (lambda v: v if v is None or not m or v.startswith(m[1]) else m[1] + v)
    out |= {"newest": shown(newest), "newest_in_series": shown(same[-1] if same else None)}
    mine = _same_key(version)
    if _same_key(newest) > mine:
        out["status"] = "newer"
    elif _same_key(newest) < mine:
        out["status"] = "ahead"     # e.g. a commit between releases
    else:
        out["status"] = "up to date"
    return out


def upstream(ctx: Context, names: list[str] | None = None, jobs: int = 8) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    if names:
        recipes = [load_recipe(n, ctx.recipes) for n in names]
    else:
        recipes = [load_recipe(str(d), ctx.recipes) for d in sorted(ctx.recipes.iterdir())
                   if (d / "recipe.toml").is_file()]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(check_upstream, recipes))
    report = {"checked": now(), "recipes": results}
    try:
        ctx.cache.mkdir(parents=True, exist_ok=True)
        if not names:
            tmp = ctx.cache / ".upstream.json.tmp"
            tmp.write_text(json.dumps(report, indent=1))
            tmp.chmod(0o644)
            tmp.replace(ctx.cache / "upstream.json")
    except OSError:
        pass  # not root: the report is printed, not kept
    return results


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _print(obj, as_json: bool, text: str) -> None:
    print(json.dumps(obj, indent=2) if as_json else text)


# --------------------------------------------------------------------------
# Clean the cache
# --------------------------------------------------------------------------


def _all_recipes(ctx: Context) -> list[Recipe]:
    """Every recipe in the recipes directory. One that does not load is an
    error: its sources would otherwise look unused."""
    if not ctx.recipes.is_dir():
        raise LpkgError(f"no recipes directory at {ctx.recipes} (set LPKG_RECIPES)")
    recipes, errors = [], []
    for d in sorted(ctx.recipes.iterdir()):
        if (d / "recipe.toml").is_file():
            try:
                recipes.append(load_recipe(str(d), ctx.recipes))
            except LpkgError as exc:
                errors.append(str(exc))
    if errors:
        raise LpkgError("cannot tell which sources are in use:\n  " + "\n  ".join(errors))
    if not recipes:
        raise LpkgError(f"no recipes in {ctx.recipes}: refusing to treat every source as unused")
    return recipes


def _size(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


PART_GRACE = 6 * 3600    # a *.part younger than this may belong to a running build


def clean(ctx: Context, dry_run: bool = False) -> list[dict]:
    """Remove what no installed package and no current recipe needs: package
    archives of other versions, downloads and git mirrors that no recipe
    uses any longer, and interrupted downloads (*.part). The archive of
    each installed version stays, so it can be reinstalled without a
    rebuild; so do git-lfs objects (sources/lfs), which are small."""
    recipes = _all_recipes(ctx)
    keep_archives = {f"{r['name']}-{r['version']}.tar.xz" for r in ctx.db().packages()}
    keep_archives |= {f"{r.full_name}.tar.xz" for r in recipes}
    keep_sources = {src.filename for r in recipes for src in r.sources if not src.is_git}
    keep_mirrors = {_mirror_path(ctx, src).name for r in recipes for src in r.sources if src.is_git}

    def busy(f: Path) -> bool:
        # an lpkg build may be downloading or writing it right now
        try:
            return f.name.endswith(".part") and time.time() - f.lstat().st_mtime < PART_GRACE
        except OSError:
            return True

    candidates: list[tuple[Path, str]] = []
    if ctx.packages_dir.is_dir():
        for f in sorted(ctx.packages_dir.iterdir()):
            if busy(f):
                continue
            if f.name.endswith(".part") or (f.name.endswith(".tar.xz") and f.name not in keep_archives):
                candidates.append((f, "package archive of a version that is not installed"))
    if ctx.sources_dir.is_dir():
        for f in sorted(ctx.sources_dir.iterdir()):
            if f.name in ("git", "lfs") or busy(f):
                continue
            if f.name.endswith(".part"):
                candidates.append((f, "interrupted download"))
            elif f.name not in keep_sources:
                candidates.append((f, "download no recipe uses"))
        git = ctx.sources_dir / "git"
        if git.is_dir():
            for m in sorted(git.iterdir()):
                if m.name not in keep_mirrors and not busy(m):
                    candidates.append((m, "git mirror no recipe uses"))

    removed = []
    for path, why in candidates:
        size = _size(path)
        if not dry_run:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        removed.append({"path": str(path), "bytes": size, "reason": why})
    return removed


def _human(n: int) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lpkg", description=__doc__.splitlines()[0])
    p.add_argument("--root", default=os.environ.get("LPKG_ROOT", DEFAULT_ROOT))
    p.add_argument("--db", default=os.environ.get("LPKG_DB"))
    p.add_argument("--cache", default=os.environ.get("LPKG_CACHE", DEFAULT_CACHE))
    p.add_argument("--recipes", default=default_recipes())
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--version", action="version", version=f"lpkg {VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("fetch", help="download and verify sources")
    s.add_argument("recipe")
    s.add_argument("--allow-unverified", action="store_true")

    s = sub.add_parser("build", help="build a package archive from a recipe")
    s.add_argument("recipe")
    s.add_argument("--keep-work", action="store_true")
    s.add_argument("--allow-unverified", action="store_true")
    s.add_argument("-j", "--jobs", type=int)

    s = sub.add_parser("install", help="install a package archive, or build+install a recipe")
    s.add_argument("target", help="path to .tar.xz or recipe name")
    s.add_argument("--force", action="store_true")
    s.add_argument("--no-snapshot", action="store_true",
                   help="do not take a btrfs snapshot of / first")

    s = sub.add_parser("remove", help="remove an installed package")
    s.add_argument("name")
    s.add_argument("--force", action="store_true")
    s.add_argument("--no-snapshot", action="store_true",
                   help="do not take a btrfs snapshot of / first")

    s = sub.add_parser("adopt", help="register a hand-installed package (e.g. from the LFS book)")
    s.add_argument("name")
    s.add_argument("version")
    s.add_argument("--description", default="")

    sub.add_parser("list", help="list installed packages")
    s = sub.add_parser("info", help="show package details")
    s.add_argument("name")
    s = sub.add_parser("files", help="list files of a package")
    s.add_argument("name")
    s = sub.add_parser("owner", help="which package owns a file")
    s.add_argument("path")
    sub.add_parser("needs-rebuild", help="packages built against an older dependency (e.g. kernel modules)")
    s = sub.add_parser("upstream", help="compare the recipes with the newest upstream releases")
    s.add_argument("names", nargs="*", help="only these recipes (default: all)")
    s.add_argument("--all", action="store_true", help="also list the ones that are up to date")
    s = sub.add_parser("upgrade", help="rebuild installed packages whose recipe has a newer version")
    s.add_argument("names", nargs="*", help="only these packages (default: all)")
    s.add_argument("-n", "--dry-run", action="store_true", help="only show what would be done")
    s.add_argument("--no-snapshot", action="store_true",
                   help="do not take a btrfs snapshot of / first")

    s = sub.add_parser("clean", help="remove old package archives and unused sources from the cache")
    s.add_argument("-n", "--dry-run", action="store_true", help="only show what would be removed")

    args = p.parse_args(argv)
    root = Path(args.root)
    db_path = Path(args.db) if args.db else root / DEFAULT_DB.lstrip("/")
    ctx = Context(root=root, db_path=db_path, cache=Path(args.cache), recipes=Path(args.recipes))

    try:
        if args.cmd == "fetch":
            for path in fetch(ctx, load_recipe(args.recipe, ctx.recipes), args.allow_unverified):
                print(path)
        elif args.cmd == "build":
            print(build(ctx, load_recipe(args.recipe, ctx.recipes), args.keep_work,
                        args.allow_unverified, args.jobs))
        elif args.cmd == "install":
            target = Path(args.target)
            if target.is_file() and target.name.endswith((".tar.xz", ".tar.gz", ".tar")):
                archive = target
            else:
                archive = build(ctx, load_recipe(args.target, ctx.recipes))
            snapshot_before(root, "install " + re.sub(r"\.tar(\.\w+)?$", "", archive.name),
                            not args.no_snapshot)
            install(ctx, archive, args.force)
        elif args.cmd == "remove":
            if ctx.db().package(args.name) is None:
                raise LpkgError(f"{args.name} is not installed")
            snapshot_before(root, f"remove {args.name}", not args.no_snapshot)
            remove(ctx, args.name, args.force)
        elif args.cmd == "adopt":
            adopt(ctx, args.name, args.version, args.description)
        elif args.cmd == "list":
            rows = [dict(r) | {"run_depends": json.loads(r["run_depends"]),
                               "rebuild_with": json.loads(r["rebuild_with"])}
                    for r in ctx.db().packages()]
            _print(rows, args.json, "\n".join(
                f"{r['name']:<28} {r['version']:<16}{' (adopted)' if r['adopted'] else ''}"
                for r in rows))
        elif args.cmd == "info":
            row = ctx.db().package(args.name)
            if row is None:
                raise LpkgError(f"{args.name} is not installed")
            info = dict(row) | {"run_depends": json.loads(row["run_depends"]),
                                "rebuild_with": json.loads(row["rebuild_with"]),
                                "file_count": len(ctx.db().files(args.name))}
            info.pop("pre_remove", None)
            _print(info, args.json, "\n".join(f"{k}: {v}" for k, v in info.items()))
        elif args.cmd == "files":
            files = ["/" + r["path"] for r in ctx.db().files(args.name)]
            _print(files, args.json, "\n".join(files))
        elif args.cmd == "owner":
            relpath = rel(args.path)
            if Path(args.path).is_absolute():
                try:    # a real path on this system, symlinks resolved
                    relpath = rel(str(Path(args.path).resolve().relative_to(root.resolve())))
                except ValueError:
                    pass    # a path inside --root, e.g. /usr/bin/x in a staging root
            row = ctx.db().owner(relpath)
            if row is None:
                raise LpkgError(f"/{relpath} is not owned by any package")
            _print({"path": "/" + relpath, "package": row["package"]}, args.json, row["package"])
        elif args.cmd == "needs-rebuild":
            items = needs_rebuild(ctx)
            _print(items, args.json, "\n".join(
                f"{i['package']}: built against {i['dependency']} {i['built_against']}, "
                f"installed {i['installed']}" for i in items) or "nothing to rebuild")
        elif args.cmd == "upstream":
            results = upstream(ctx, args.names)
            shown = [r for r in results
                     if args.all or args.names or r["status"] not in ("up to date", "local")]
            lines = []
            for r in shown:
                extra = ""
                if r.get("newest_in_series") and r["newest_in_series"] != r.get("newest"):
                    extra = f"  (in its series: {r['newest_in_series']})"
                lines.append(f"{r['name']:<28} {r['version']:<14} "
                             f"{r.get('newest') or '?':<14} {r['status']}{extra}"
                             + (f": {r['reason']}" if r.get("reason") else ""))
            newer = sum(r["status"] == "newer" for r in results)
            _print(shown, args.json, "\n".join(lines + [f"{newer} of {len(results)} recipes "
                                                         "have a newer upstream release"]))
        elif args.cmd == "clean":
            removed = clean(ctx, args.dry_run)
            total = _human(sum(r["bytes"] for r in removed))
            verb = "would free" if args.dry_run else "freed"
            _print(removed, args.json, "\n".join(
                [f"{_human(r['bytes']):>10}  {r['path']}  ({r['reason']})" for r in removed]
                + [f"{verb} {total} in {len(removed)} item(s)" if removed
                   else "nothing to remove"]))
        elif args.cmd == "upgrade":
            plan = upgrade_plan(ctx, args.names)
            shown = [{k: v for k, v in i.items() if k != "recipe"} for i in plan]
            text = "\n".join(f"{i['name']:<20} {i['installed']} → {i['version']}"
                             f"{'' if i['reason'] == 'newer recipe' else '  (' + i['reason'] + ')'}"
                             for i in shown) or "everything is up to date"
            if args.dry_run or not plan:
                _print(shown, args.json, text)
            else:
                log("upgrading:\n" + text)
                try:
                    upgrade(ctx, plan, not args.no_snapshot)
                except LpkgError as exc:
                    if getattr(exc, "done", None):   # something changed: say what still runs it
                        restart_advice(root, quiet=True)
                    raise
                _print(shown, args.json, f"upgraded {len(plan)} package{'s' * (len(plan) > 1)}")
                restart_advice(root, quiet=args.json)
    except LpkgError as exc:
        log(f"error: {exc}")
        return 1
    except subprocess.CalledProcessError as exc:
        log(f"error: hook failed with exit code {exc.returncode}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
