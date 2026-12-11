"""Security advisories: parsing the LFS page, fixing versions, matching."""

import datetime as dt
import io
import json
import sqlite3
from pathlib import Path

import pytest

from ai_agent import advisories as adv
from ai_agent import health, mcp_packages as mp
from test_mcp_packages import lpkg_schema

SAMPLE = (Path(__file__).parent / "data/advisories-sample.html").read_text()
NOW = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.timezone.utc)


def by_id(items):
    return {a["id"]: a for a in items}


def test_parse_the_real_page():
    found = by_id(adv.parse(SAMPLE))
    assert len(found) == 11
    node = found["sa-13.1-161"]
    assert (node["release"], node["package"], node["date"], node["severity"]) == \
        ("13.1", "node", "2026-12-10", "High")
    assert node["fixed"] == ["26.15.0"]
    assert "CVE-2026-143941" in node["refs"]
    assert "<" not in node["text"] and "Update to Node.js-26.15.0" in node["text"]


@pytest.mark.parametrize("sa, fixed", [
    ("sa-13.1-161", ["26.15.0"]),                 # "Update to Node.js-26.15.0 or later"
    ("sa-13.1-001", ["3.2.0"]),                   # "Upgrading from Kea 3.0.0 to 3.2.0"
    ("sa-13.1-046", ["4.0.3"]),                   # "OpenSSL-4.0.3 fixes 14 ..."
    ("sa-13.1-021", ["4.0.2"]),                   # "OpenSSL 4.0.2 is a security patch release"
    ("sa-13.1-072", ["128"]),                     # "polkit 128 fixes"
    ("sa-13.1-128", []),                          # two other libraries' versions
])
def test_fixed_versions(sa, fixed):
    assert by_id(adv.parse(SAMPLE))[sa]["fixed"] == fixed


def test_kernel_lists_one_version_per_stable_series():
    kernel = by_id(adv.parse(SAMPLE))["sa-13.1-102"]
    assert kernel["package"] == "linux-kernel"
    assert {"6.12.113", "7.2.10", "7.3"} <= set(kernel["fixed"])


def test_a_patch_is_noticed():
    glibc = by_id(adv.parse(SAMPLE))["sa-13.1-101"]
    assert glibc["patch"] and glibc["fixed"] == ["2.44"]


def test_fixed_versions_from_free_text():
    assert adv.fixed_versions("foo", "Users should update to foo-1.2.3 or later.") == ["1.2.3"]
    assert adv.fixed_versions("python", "update to Python 3.15.2 or later. See") == ["3.15.2"]
    assert adv.fixed_versions("bind", "all users of BIND should update to 9.20.30 as soon "
                                      "as possible.") == ["9.20.30"]
    assert adv.fixed_versions("libxml2", "affects all libxml2 versions prior to 2.15.4 and is "
                                         "fixed by adding checks") == ["2.15.4"]
    assert adv.fixed_versions("xz", "XZ Utils 5.8.4 fixes a single vulnerability.") == ["5.8.4"]
    assert adv.fixed_versions("openjdk", "Users should update to the most recent version.") == []


@pytest.mark.parametrize("installed, fixed, ok", [
    ("4.0.1", ["4.0.3"], False),
    ("4.0.3", ["4.0.3"], True),
    ("4.1.0", ["4.0.3"], True),
    ("7.2.11", ["6.12.113", "7.2.10", "7.3"], True),    # its own series is fixed
    ("7.2.9", ["6.12.113", "7.2.10", "7.3"], False),
    ("7.1.4", ["6.12.113", "7.2.10", "7.3"], None),     # a series it does not name
    ("6.1.20", ["6.12.113", "7.2.10", "7.3"], False),    # below all of them
    ("2.8.3", ["2.11.0"], False),                        # one version: "or later"
    ("7.3.9", ["6.12.113", "7.2.10", "7.3"], True),
    ("3530400", ["3.53.5"], False),                      # SQLite's tarball numbering
    ("7.1.2-36", ["7.1.2-37"], False),
    ("153.8.0esr", ["153.8.0esr"], True),
    ("127", ["128"], False),
    ("2.8.3", ["282"], None),                            # a typo in the advisory
])
def test_is_fixed(installed, fixed, ok):
    assert adv.is_fixed(installed, fixed) is ok


def pkg(name, version, installed="2026-09-20T10:00:00+00:00"):
    return {"name": name, "version": version, "installed_at": installed}


def test_match():
    found = adv.match(adv.parse(SAMPLE), [
        pkg("openssl", "4.0.1"), pkg("glibc", "2.44"), pkg("linux", "7.3.9"),
        pkg("expat", "2.8.3"), pkg("polkit", "128"), pkg("tool", "1.0")])
    got = {(m["id"], m["package"]): m["status"] for m in found}
    assert got == {
        ("sa-13.1-046", "openssl"): "affected",
        ("sa-13.1-021", "openssl"): "affected",
        ("sa-13.1-045", "expat"): "affected",
        ("sa-13.1-101", "glibc"): "check",      # a patch for the installed 2.44
    }  # not sa-13.0-138 ("expat-282", a typo): older than the install, so not "check"
    assert [m["date"] for m in found] == sorted((m["date"] for m in found), reverse=True)


def test_match_by_alias_and_spelling():
    found = adv.match(adv.parse(SAMPLE), [pkg("linux", "7.2.9"), pkg("nodejs", "26.14.0")])
    assert {(m["id"], m["package"]) for m in found} == {
        ("sa-13.1-102", "linux"), ("sa-13.1-161", "nodejs")}


@pytest.mark.parametrize("advisory,installed", [
    ("xorg-libraries", "xorg-libs"),       # the name docs/bygglista.md asks for
    ("freetype2", "freetype"),
    ("freetype", "freetype2"),
    ("libsoup", "libsoup3"),
    ("tiff", "libtiff"),
    ("udisks2", "udisks"),
    ("rust", "rustc"),
    ("lcms2", "little-cms"),
    ("openjpeg", "openjpeg2"),
    ("wpa_supplicant", "wpa-supplicant"),  # punctuation needs no alias
])
def test_candidates_by_alias(advisory, installed):
    assert adv.candidates(advisory, {adv.norm(installed): pkg(installed, "1")})


def test_installed_after_the_advisory_needs_no_reading():
    glibc_later = pkg("glibc", "2.44", installed="2026-12-01T00:00:00+00:00")
    assert adv.match(adv.parse(SAMPLE), [glibc_later]) == []


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "db.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(lpkg_schema())
    for name, version, adopted in [("openssl", "4.0.1", 1), ("glibc", "2.44", 1),
                                   ("expat", "2.11.0", 1), ("linux", "7.3.9", 0)]:
        conn.execute("INSERT INTO packages (name, version, installed_at, adopted) "
                     "VALUES (?, ?, '2026-09-20T10:00:00+00:00', ?)", (name, version, adopted))
    conn.commit()
    conn.close()
    return path


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_keeps_the_installed_release_and_later(tmp_path, monkeypatch):
    requests = []

    def opener(req, timeout):
        requests.append(req)
        return Response(SAMPLE.encode())

    store = tmp_path / "state/advisories.json"
    data = adv.fetch(store, release="13.1", opener=opener, now=NOW)
    assert requests[0].full_url == adv.URL
    assert b"stype=all" in requests[0].data
    assert {a["release"] for a in data["advisories"]} == {"13.1"}
    assert json.loads(store.read_text())["fetched"] == "2026-12-10T12:00:00+00:00"
    assert oct(store.stat().st_mode & 0o777) == "0o644"
    assert len(adv.fetch(store, release="13.0", opener=opener)["advisories"]) == 10


def test_fetch_refuses_a_changed_page(tmp_path):
    with pytest.raises(adv.AdvisoryError, match="has the page changed"):
        adv.fetch(tmp_path / "a.json", release="13.1",
                  opener=lambda req, timeout: Response(b"<html>maintenance</html>"))
    assert not (tmp_path / "a.json").exists()


def test_installed_release(tmp_path, monkeypatch):
    monkeypatch.delenv("AI_LFS_RELEASE", raising=False)
    (tmp_path / "lfs-release").write_text("13.1-systemd\n")
    assert adv.installed_release(tmp_path / "lfs-release") == "13.1"
    assert adv.installed_release(tmp_path / "none") == adv.DEFAULT_RELEASE


def saved(tmp_path, monkeypatch, fetched=NOW):
    store = Path(str(tmp_path / "no-advisories/advisories.json"))
    adv.fetch(store, release="13.1", now=fetched,
              opener=lambda req, timeout: Response(SAMPLE.encode()))
    return store


def test_health_findings(tmp_path, monkeypatch, db):
    monkeypatch.setenv("LPKG_DB", str(db))
    store = saved(tmp_path, monkeypatch)
    found = by_id(health.security(store, now=NOW))
    assert set(found) == {"advisory:openssl:sa-13.1-021,sa-13.1-046",
                          "advisory:glibc:sa-13.1-101"}
    openssl = found["advisory:openssl:sa-13.1-021,sa-13.1-046"]
    assert openssl["severity"] == "problem"            # one is rated High
    assert openssl["title"] == "openssl 4.0.1: 2 security advisories, worst High"
    assert "Fixed in openssl 4.0.3" in openssl["detail"]
    assert "sa-13.1-046" in openssl["ask"]
    glibc = found["advisory:glibc:sa-13.1-101"]
    assert glibc["severity"] == "info" and "read" in glibc["title"]


def test_health_stale_and_missing(tmp_path, monkeypatch, db):
    monkeypatch.setenv("LPKG_DB", str(db))
    store = tmp_path / "no-advisories/advisories.json"
    assert health.security(store) == []                     # not installed
    store.parent.mkdir()
    assert [f["id"] for f in health.security(store)] == ["advisories:never"]
    saved(tmp_path, monkeypatch, fetched=NOW - dt.timedelta(days=5))
    stale = by_id(health.security(store, now=NOW))["advisories:stale"]
    assert stale["severity"] == "warning" and "5 days" in stale["title"]


def test_mcp_tool(tmp_path, monkeypatch, db):
    monkeypatch.setenv("LPKG_DB", str(db))
    saved(tmp_path, monkeypatch)
    result = mp.security_advisories()
    assert result["release"] == "13.1"
    assert {m["id"] for m in result["matches"]} == {"sa-13.1-046", "sa-13.1-021", "sa-13.1-101"}
    one = mp.security_advisories("sa-13.1-046")
    assert one["package"] == "openssl" and "CVE" in one["text"]
    with pytest.raises(mp.ToolError, match="no advisory"):
        mp.security_advisories("sa-99.9-001")


def test_mcp_tool_before_the_first_fetch(monkeypatch, db):
    monkeypatch.setenv("LPKG_DB", str(db))
    assert "no advisories fetched yet" in mp.security_advisories()["note"]


def test_cli(tmp_path, monkeypatch, db, capsys):
    monkeypatch.setenv("LPKG_DB", str(db))
    saved(tmp_path, monkeypatch)
    assert adv.main([]) == 0
    out = capsys.readouterr().out
    assert "sa-13.1-046  High     openssl 4.0.1 → 4.0.3  (affected)" in out
    assert "glibc 2.44 → 2.44  (read it)" in out
    assert adv.main(["--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["matches"]) == 3
    assert adv.main(["show", "sa-13.1-161"]) == 0
    assert "Node.js 26.15.0" in capsys.readouterr().out
    assert adv.main(["show", "sa-1.0-1"]) == 1


def test_match_names_a_recipe_with_the_fix():
    found = adv.match(adv.parse(SAMPLE), [pkg("openssl", "4.0.1")], {"openssl": "4.0.2"})
    recipe = {m["id"]: m.get("recipe") for m in found}
    assert recipe == {"sa-13.1-021": "4.0.2",       # fixed in 4.0.2
                      "sa-13.1-046": None}          # needs 4.0.3


def test_recipe_versions(tmp_path):
    for name, text in [("openssl", '[package]\nname = "openssl"\nversion = "4.1.0"\n'),
                       ("broken", "not toml [")]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "recipe.toml").write_text(text)
    assert adv.recipe_versions(tmp_path) == {"openssl": "4.1.0"}


def test_health_finding_offers_the_recipe(tmp_path, monkeypatch, db):
    monkeypatch.setenv("LPKG_DB", str(db))
    store = saved(tmp_path, monkeypatch)
    recipes = tmp_path / "recipes"
    (recipes / "openssl").mkdir(parents=True)
    (recipes / "openssl/recipe.toml").write_text('[package]\nname = "openssl"\nversion = "4.1.0"\n')
    found = by_id(health.security(store, now=NOW, recipes=recipes))
    openssl = found["advisory:openssl:sa-13.1-021,sa-13.1-046"]
    assert openssl["detail"].endswith("Update: sudo lpkg upgrade openssl (4.1.0).")
    assert "the recipe has 4.1.0. Should I update it now?" in openssl["ask"]
    assert "Update:" not in found["advisory:glibc:sa-13.1-101"]["detail"]


@pytest.mark.parametrize("installed, fixed, want", [
    ("6.12.100", ["6.12.113", "7.2.10", "7.3"], "6.12.113"),
    ("6.1.20", ["6.12.113", "7.2.10", "7.3"], "6.12.113"),
    ("4.0.1", ["4.0.3"], "4.0.3"),
    ("2.8.3", ["282"], None),
])
def test_fixing_version(installed, fixed, want):
    assert adv.fixing_version(installed, fixed) == want


def test_a_series_the_advisory_does_not_name_is_for_a_person():
    found = adv.match(adv.parse(SAMPLE), [pkg("linux", "7.1.4")])   # 6.18.56, 7.2.10 named
    assert [(m["id"], m["status"]) for m in found] == [("sa-13.1-102", "check")]


def test_adopted_packages_are_read_about_whatever_their_date():
    """Registered with lpkg adopt after the advisory, but built from the book
    before it: the glibc patch advisory still concerns it."""
    later = dict(pkg("glibc", "2.44", installed="2026-12-01T00:00:00+00:00"), adopted=1)
    assert [m["status"] for m in adv.match(adv.parse(SAMPLE), [later])] == ["check"]


def test_only_a_newer_recipe_is_offered():
    hand_built = pkg("openssl", "4.1.1")
    assert all("recipe" not in m for m in adv.match(
        adv.parse(SAMPLE), [pkg("openssl", "4.0.1")], {"openssl": "4.0.1"}))
    assert adv.match(adv.parse(SAMPLE), [hand_built], {"openssl": "4.1.0"}) == []
    assert adv.newer("4.1.0", "4.0.1") and not adv.newer("4.1.0", "4.1.1")


def test_acknowledge(tmp_path, monkeypatch, db, capsys):
    ack = tmp_path / "ack"
    monkeypatch.setenv("AI_ADVISORIES_ACK", str(ack))
    monkeypatch.setenv("LPKG_DB", str(db))
    saved(tmp_path, monkeypatch)
    assert {m["id"] for m in adv.matches()["matches"]} == {"sa-13.1-046", "sa-13.1-021",
                                                          "sa-13.1-101"}
    assert adv.main(["ack", "sa-13.1-101", "upstream", "fixes", "patch", "applied"]) == 0
    assert "acknowledged" in capsys.readouterr().out
    assert adv.acknowledged() == {"sa-13.1-101"}
    assert "sa-13.1-101  # " in ack.read_text() and "patch applied" in ack.read_text()
    result = adv.matches()
    assert result["acknowledged"] == 1
    assert "sa-13.1-101" not in {m["id"] for m in result["matches"]}
    assert adv.acknowledge("sa-13.1-101", path=ack) is False
    with pytest.raises(adv.AdvisoryError):
        adv.acknowledge("rm -rf", path=ack)
    found = by_id(health.security(tmp_path / "no-advisories/advisories.json", now=NOW))
    assert "advisory:glibc:sa-13.1-101" not in found
