"""MCP server: read-only view of the packages lpkg manages.

Reads lpkg's SQLite database directly, opened read-only (the agent's sandbox
makes the file system read-only anyway, and `lpkg` itself would try to
create its tables). Recipes are read to tell which installed packages have a
newer recipe. Nothing here installs, removes or builds; that will be a
separate server behind polkit.

Run as a stdio MCP server:  ai-mcp-packages
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import sqlite3
import tomllib
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import advisories
from .config import ConfigError, load_config
from . import flatpaks as _flatpaks
from .mcp_common import READ_ONLY, audit, setup_logging

DEFAULT_DB = "/var/lib/lpkg/db.sqlite"
DEFAULT_RECIPES = "/usr/src/ai-native-lfs/recipes"
MAX_FILES = 500
MAX_VERIFY_FILES = 5000

log = logging.getLogger("ai-mcp-packages")

server = MCPServer(
    "packages",
    instructions=(
        "Read-only view of the software installed with lpkg, the system's "
        "package manager: installed packages and versions, which package owns "
        "a file, files changed since installation, packages that need a rebuild "
        "(e.g. kernel modules after a kernel update) and newer recipes. Packages "
        "built by hand from the LFS/BLFS books are listed as 'adopted' and have "
        "no file list. Security advisories from LFS and BLFS are matched against "
        "the installed versions. It cannot install or remove anything."),
)


def _db_path() -> Path:
    return Path(os.environ.get("LPKG_DB", DEFAULT_DB))


def _recipes_dir() -> Path:
    return Path(os.environ.get("LPKG_RECIPES", DEFAULT_RECIPES))


def _connect() -> sqlite3.Connection:
    path = _db_path()
    if not path.is_file():
        raise ToolError(f"no lpkg database at {path}: lpkg has not installed anything yet")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _query(sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn = _connect()
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error as exc:
        raise ToolError(f"cannot read the lpkg database: {exc}") from exc
    finally:
        conn.close()


def _package(name: str) -> sqlite3.Row:
    rows = _query("SELECT * FROM packages WHERE name = ?", (name,))
    if not rows:
        raise ToolError(f"{name} is not installed (see list_packages)")
    return rows[0]


def _never_read() -> list[str]:
    try:
        return load_config().privacy.never_read
    except ConfigError:
        return []


@server.tool(annotations=READ_ONLY)
def list_packages(pattern: str | None = None) -> list[dict]:
    """Installed packages with version. `pattern` filters names with shell
    wildcards, e.g. "cosmic-*" or "*nvidia*"."""
    audit(log, "list_packages", pattern=pattern)
    rows = _query("SELECT name, version, adopted, installed_at FROM packages ORDER BY name")
    return [{"name": r["name"], "version": r["version"], "adopted": bool(r["adopted"]),
             "installed_at": r["installed_at"]}
            for r in rows if pattern is None or fnmatch.fnmatch(r["name"], pattern)]


@server.tool(annotations=READ_ONLY)
def package_info(name: str) -> dict:
    """Version, description, dependencies and file count of an installed package."""
    audit(log, "package_info", name=name)
    r = _package(name)
    files = _query("SELECT count(*) AS n FROM files WHERE package = ?", (name,))[0]["n"]
    return {"name": r["name"], "version": r["version"], "description": r["description"],
            "installed_at": r["installed_at"], "adopted": bool(r["adopted"]),
            "run_depends": json.loads(r["run_depends"]),
            "built_against": json.loads(r["rebuild_with"]), "file_count": files}


@server.tool(annotations=READ_ONLY)
def package_files(name: str, limit: int = 100) -> dict:
    """Files installed by a package (at most `limit`, max 500)."""
    audit(log, "package_files", name=name, limit=limit)
    _package(name)
    limit = max(1, min(limit, MAX_FILES))
    rows = _query("SELECT path, is_config FROM files WHERE package = ? ORDER BY path", (name,))
    return {"total": len(rows), "files": [
        "/" + r["path"] + (" (config)" if r["is_config"] else "") for r in rows[:limit]]}


@server.tool(annotations=READ_ONLY)
def file_owner(path: str) -> dict:
    """Which lpkg package installed a file, e.g. /usr/bin/goose."""
    audit(log, "file_owner", path=path)
    relpath = os.path.normpath(path).lstrip("/")
    rows = _query("SELECT package FROM files WHERE path = ?", (relpath,))
    return {"path": "/" + relpath, "package": rows[0]["package"] if rows else None}


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@server.tool(annotations=READ_ONLY)
def verify_package(name: str) -> dict:
    """Compare a package's files with the checksums recorded at installation:
    files that are missing or changed. Configuration files are expected to
    change and are reported separately. Only checksums are compared; no file
    content is returned."""
    audit(log, "verify_package", name=name)
    _package(name)
    rows = _query("SELECT path, sha256, is_config FROM files WHERE package = ? ORDER BY path",
                  (name,))
    protected = _never_read()
    result = {"checked": 0, "missing": [], "changed": [], "changed_config": [],
              "not_checked": []}
    for r in rows[:MAX_VERIFY_FILES]:
        path = "/" + r["path"]
        if r["sha256"] is None:  # directories, symlinks
            continue
        if any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch(path, p.rstrip("/") + "/*")
               for p in protected):
            result["not_checked"].append(path)
            continue
        try:
            digest = _sha256(path)
        except FileNotFoundError:
            result["missing"].append(path)
            continue
        except OSError:
            result["not_checked"].append(path)
            continue
        result["checked"] += 1
        if digest != r["sha256"]:
            result["changed_config" if r["is_config"] else "changed"].append(path)
    if len(rows) > MAX_VERIFY_FILES:
        result["truncated_at"] = MAX_VERIFY_FILES
    return result


@server.tool(annotations=READ_ONLY)
def needs_rebuild() -> list[dict]:
    """Packages built against another version of a dependency than the one
    installed now, e.g. nvidia-open after a kernel update. Same as
    `lpkg needs-rebuild`."""
    audit(log, "needs_rebuild")
    rows = _query("SELECT name, version, rebuild_with FROM packages ORDER BY name")
    installed = {r["name"]: r["version"] for r in rows}
    return [{"package": r["name"], "dependency": dep, "built_against": built,
             "installed": installed.get(dep)}
            for r in rows for dep, built in json.loads(r["rebuild_with"]).items()
            if installed.get(dep) != built]


@server.tool(annotations=READ_ONLY)
def available_updates() -> list[dict]:
    """Installed packages whose recipe has a newer version than the installed
    one (the recipes in /usr/src/ai-native-lfs/recipes, updated with git pull).
    Adopted packages, built by hand from the LFS/BLFS books, are listed when a
    recipe exists for them (security updates of LFS packages): lpkg install
    replaces the hand-built version."""
    audit(log, "available_updates")
    rows = _query("SELECT name, version, adopted FROM packages ORDER BY name")
    out = []
    for r in rows:
        recipe = _recipes_dir() / r["name"] / "recipe.toml"
        try:
            version = tomllib.loads(recipe.read_text())["package"]["version"]
        except (OSError, tomllib.TOMLDecodeError, KeyError):
            continue
        if advisories.newer(version, r["version"]):
            out.append({"package": r["name"], "installed": r["version"], "recipe": version,
                        "adopted": bool(r["adopted"])})
    return out


UPSTREAM = Path(os.environ.get("AI_UPSTREAM", "/var/cache/ai-upstream/upstream.json"))


def load_upstream(path: Path | None = None) -> dict | None:
    """The last `lpkg upstream` run of ai-upstream.timer (weekly)."""
    try:
        return json.loads((path or UPSTREAM).read_text())
    except (OSError, ValueError):
        return None


@server.tool(annotations=READ_ONLY)
def upstream_versions() -> dict:
    """Recipes whose upstream project has released a newer version than the
    recipe builds (checked weekly with `lpkg upstream` against git tags and
    download pages). Not an installable update: someone has to update the
    recipe first. Security fixes show up in security_advisories instead."""
    audit(log, "upstream_versions")
    data = load_upstream()
    if data is None:
        raise ToolError("not checked yet: ai-upstream.timer runs `lpkg upstream` weekly")
    recipes = data.get("recipes", [])
    return {"checked": data.get("checked"),
            "newer": [r for r in recipes if r.get("status") == "newer"],
            "unknown": [{"name": r["name"], "reason": r.get("reason")}
                        for r in recipes if r.get("status") == "unknown"],
            "up_to_date": len([r for r in recipes if r.get("status") == "up to date"])}


@server.tool(annotations=READ_ONLY)
def security_advisories(advisory_id: str | None = None) -> dict:
    """LFS/BLFS security advisories that concern installed packages. An LFS
    system gets no security updates from a distribution: the LFS and BLFS
    editors publish advisories instead, fetched once a day from
    linuxfromscratch.org (ai-advisories.timer). Each match is 'affected'
    (installed older than the fixing version) or 'check' (the fix is a patch
    or a setting: read the advisory). Give advisory_id (e.g. sa-13.1-046) for
    its whole text, with the CVEs. Advisories the user has acknowledged
    (sudo ai-advisories ack ID, after dealing with them) are left out; only
    the user can acknowledge. To fix: a newer recipe (lpkg), or for
    adopted packages a rebuild by the instructions in the current LFS/BLFS
    book."""
    audit(log, "security_advisories", advisory_id=advisory_id)
    if advisory_id:
        found = advisories.advisory(advisory_id)
        if found is None:
            raise ToolError(f"no advisory {advisory_id} among the fetched ones")
        return found
    try:
        return advisories.matches()
    except sqlite3.Error as exc:
        raise ToolError(f"cannot read the lpkg database: {exc}") from exc


@server.tool(annotations=READ_ONLY)
def flatpak_apps() -> dict:
    """Flatpak programs and runtimes installed for the whole system (from
    Flathub; ones installed in a user's home are not visible here), and
    whether the NVIDIA userspace for Flatpak matches the loaded driver
    (org.freedesktop.Platform.GL.nvidia-<version>; fixed by flatpak update),
    and the updates waiting on Flathub (checked daily)."""
    audit(log, "flatpak_apps")
    out = _flatpaks.status()
    if out.get("installed"):
        ups = _flatpaks.load_updates()
        out["updates"] = ({"checked": ups.get("checked"), "waiting": ups.get("updates", []),
                           "error": ups.get("error")} if ups else
                          "not checked yet (ai-flatpak-updates.timer runs daily)")
    return out


def main() -> None:
    setup_logging("ai-mcp-packages")
    server.run()


if __name__ == "__main__":
    main()
