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
import datetime as _dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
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
DEFAULT_RECIPES = "/usr/src/lpkg/recipes"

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


def fetch(ctx: Context, recipe: Recipe, allow_unverified: bool = False) -> list[Path]:
    ctx.sources_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for src in recipe.sources:
        dest = ctx.sources_dir / src.filename
        if not dest.exists():
            log(f"downloading {src.url}")
            tmp = dest.with_suffix(dest.suffix + ".part")
            try:
                with urllib.request.urlopen(src.url, timeout=60) as resp, open(tmp, "wb") as out:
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
    work = Path(tempfile.mkdtemp(prefix=f"lpkg-{recipe.full_name}-"))
    try:
        src_dir = work / "src"
        pkg_dir = work / "pkg"
        src_dir.mkdir()
        pkg_dir.mkdir()
        for src, path in zip(recipe.sources, source_paths):
            if src.extract:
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
        for path in new_files:
            target = ctx.root / path
            if is_config(path) and target.exists() and not target.is_symlink():
                prev = old_files.get(path)
                if prev is None or sha256_file(target) != prev["sha256"]:
                    skip.add(path)
                    new_path = Path(str(target) + ".lpkg-new")
                    member = new_files[path]
                    data = tf.extractfile(member)
                    if data is not None:
                        new_path.write_bytes(data.read())
                        log(f"kept modified {target}; new version saved as {new_path}")

        to_extract = [m for m in members if rel(m.name) not in skip]
        # Paths were validated above. 'fully_trusted' keeps ownership, setuid
        # bits (needed by e.g. sudo) and absolute symlink targets, which
        # packages legitimately ship.
        tf.extractall(ctx.root, members=to_extract, filter="fully_trusted")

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
# CLI
# --------------------------------------------------------------------------


def _print(obj, as_json: bool, text: str) -> None:
    print(json.dumps(obj, indent=2) if as_json else text)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="lpkg", description=__doc__.splitlines()[0])
    p.add_argument("--root", default=os.environ.get("LPKG_ROOT", DEFAULT_ROOT))
    p.add_argument("--db", default=os.environ.get("LPKG_DB"))
    p.add_argument("--cache", default=os.environ.get("LPKG_CACHE", DEFAULT_CACHE))
    p.add_argument("--recipes", default=os.environ.get("LPKG_RECIPES", DEFAULT_RECIPES))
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

    s = sub.add_parser("remove", help="remove an installed package")
    s.add_argument("name")
    s.add_argument("--force", action="store_true")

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
            install(ctx, archive, args.force)
        elif args.cmd == "remove":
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
            relpath = rel(str(Path(args.path).resolve().relative_to(root.resolve()))
                          if Path(args.path).is_absolute() else args.path)
            row = ctx.db().owner(relpath)
            if row is None:
                raise LpkgError(f"/{relpath} is not owned by any package")
            _print({"path": "/" + relpath, "package": row["package"]}, args.json, row["package"])
        elif args.cmd == "needs-rebuild":
            items = needs_rebuild(ctx)
            _print(items, args.json, "\n".join(
                f"{i['package']}: built against {i['dependency']} {i['built_against']}, "
                f"installed {i['installed']}" for i in items) or "nothing to rebuild")
    except LpkgError as exc:
        log(f"error: {exc}")
        return 1
    except subprocess.CalledProcessError as exc:
        log(f"error: hook failed with exit code {exc.returncode}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
