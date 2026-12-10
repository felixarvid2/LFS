"""The packages MCP server against a database written with lpkg's own schema."""

import asyncio
import hashlib
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ai_agent import mcp_packages as mp

REPO = Path(__file__).resolve().parents[2]


def lpkg_schema() -> str:
    spec = importlib.util.spec_from_file_location("lpkg", REPO / "lpkg/lpkg.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("lpkg", mod)  # its dataclasses look themselves up there
    spec.loader.exec_module(mod)
    return mod.SCHEMA


@pytest.fixture
def system(tmp_path, monkeypatch):
    """A database with three packages, real files for 'tool', and recipes."""
    root = tmp_path / "root"
    (root / "usr/bin").mkdir(parents=True)
    (root / "etc").mkdir()
    binary, conf = root / "usr/bin/tool", root / "etc/tool.conf"
    binary.write_bytes(b"binary v1")
    conf.write_text("setting=1\n")

    def rel(p: Path) -> str:  # lpkg stores paths without the leading /
        return str(p).lstrip("/")

    db = tmp_path / "db.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(lpkg_schema())
    pkgs = [("linux", "7.3.9", "{}", 0), ("nvidia-open", "620.73.04", '{"linux": "7.3.8"}', 0),
            ("tool", "1.0", "{}", 0), ("make-ca", "1.16.1", "{}", 1)]
    for name, version, rebuild, adopted in pkgs:
        conn.execute("INSERT INTO packages (name, version, description, installed_at, adopted, "
                     "run_depends, rebuild_with) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (name, version, f"the {name} package", "2026-12-10T08:00:00+00:00",
                      adopted, '["linux"]' if name == "tool" else "[]", rebuild))
    for path, digest, is_config in [
            (binary, hashlib.sha256(b"binary v1").hexdigest(), 0),
            (conf, hashlib.sha256(b"setting=1\n").hexdigest(), 1),
            (root / "usr/bin/gone", "0" * 64, 0),
            (root / "usr/bin/link", None, 0)]:
        conn.execute("INSERT INTO files VALUES (?, 'tool', ?, ?)", (rel(path), digest, is_config))
    conn.commit()
    conn.close()

    recipes = tmp_path / "recipes"
    for name, version in [("tool", "1.1"), ("linux", "7.3.9")]:
        (recipes / name).mkdir(parents=True)
        (recipes / name / "recipe.toml").write_text(
            f'[package]\nname = "{name}"\nversion = "{version}"\n')

    db.chmod(0o444)  # the agent's sandbox: read-only
    monkeypatch.setenv("LPKG_DB", str(db))
    monkeypatch.setenv("LPKG_RECIPES", str(recipes))
    return {"root": root, "binary": binary, "conf": conf}


def test_tools_are_registered_read_only():
    tools = asyncio.run(mp.server.list_tools())
    assert {t.name for t in tools} == {
        "list_packages", "package_info", "package_files", "file_owner",
        "verify_package", "needs_rebuild", "available_updates", "security_advisories",
        "upstream_versions", "flatpak_apps"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_list_packages(system):
    names = [p["name"] for p in mp.list_packages()]
    assert names == ["linux", "make-ca", "nvidia-open", "tool"]
    assert [p["name"] for p in mp.list_packages("*nvidia*")] == ["nvidia-open"]
    assert next(p for p in mp.list_packages() if p["name"] == "make-ca")["adopted"] is True


def test_package_info(system):
    info = mp.package_info("tool")
    assert info["version"] == "1.0"
    assert info["run_depends"] == ["linux"]
    assert info["file_count"] == 4
    with pytest.raises(ToolError, match="not installed"):
        mp.package_info("nope")


def test_package_files_and_owner(system):
    files = mp.package_files("tool", limit=2)
    assert files["total"] == 4 and len(files["files"]) == 2
    assert any(f.endswith("tool.conf (config)") for f in mp.package_files("tool")["files"])
    assert mp.file_owner(str(system["binary"]))["package"] == "tool"
    assert mp.file_owner("/usr/bin/unknown")["package"] is None


def test_verify_package(system):
    assert mp.verify_package("tool") == {
        "checked": 2, "missing": [str(system["root"] / "usr/bin/gone")], "changed": [],
        "changed_config": [], "not_checked": []}
    system["binary"].write_bytes(b"tampered")
    system["conf"].write_text("setting=2\n")
    result = mp.verify_package("tool")
    assert result["changed"] == [str(system["binary"])]
    assert result["changed_config"] == [str(system["conf"])]


def test_verify_skips_never_read_paths(system, tmp_path, monkeypatch):
    cfg = tmp_path / "agent.toml"
    cfg.write_text(f"[privacy]\nnever_read = {json.dumps([str(system['root'] / 'etc')])}\n")
    monkeypatch.setenv("AI_AGENT_CONFIG", str(cfg))
    result = mp.verify_package("tool")
    assert result["not_checked"] == [str(system["conf"])]
    assert result["changed_config"] == []


def test_needs_rebuild(system):
    assert mp.needs_rebuild() == [{"package": "nvidia-open", "dependency": "linux",
                                   "built_against": "7.3.8", "installed": "7.3.9"}]


def test_available_updates(system, monkeypatch):
    assert mp.available_updates() == [
        {"package": "tool", "installed": "1.0", "recipe": "1.1", "adopted": False}]
    # An adopted package counts once a recipe exists for it (a security update).
    recipes = Path(mp._recipes_dir())
    (recipes / "make-ca").mkdir()
    (recipes / "make-ca" / "recipe.toml").write_text(
        '[package]\nname = "make-ca"\nversion = "1.16.2"\n')
    assert {"package": "make-ca", "installed": "1.16.1", "recipe": "1.16.2",
            "adopted": True} in mp.available_updates()


def test_missing_database(tmp_path, monkeypatch):
    monkeypatch.setenv("LPKG_DB", str(tmp_path / "none.sqlite"))
    with pytest.raises(ToolError, match="no lpkg database"):
        mp.list_packages()
