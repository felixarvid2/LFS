"""tools/blfs-sakerhet.py: the build list against the security advisories."""

import importlib.util
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "tools/blfs-sakerhet.py"
spec = importlib.util.spec_from_file_location("blfs_sakerhet", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

LIST = f"""## Fas 3 – Grund
[cURL]({tool.STABLE}basicnet/curl.html) och [Node.js]({tool.STABLE}general/nodejs.html)
## Fas 4 – Grafik
[FreeType]({tool.STABLE}general/freetype2.html), [annat](https://example.org/curl.html)
"""


def adv(id, package, severity, *fixed, release="13.1"):
    return {"id": id, "release": release, "package": package, "severity": severity,
            "fixed": list(fixed)}


def test_the_packages_come_from_the_links_of_the_phase():
    assert sorted(tool.linked(LIST)) == ["curl", "freetype", "nodejs"]
    assert sorted(tool.linked(LIST, "4")) == ["freetype"]
    assert tool.linked(LIST, "9") == {}


def test_only_this_release_and_the_newest_fix_worst_first():
    rows = tool.affected([
        adv("1", "curl", "Medium", "8.24.0"), adv("2", "curl", "High", "8.9.0"),
        adv("3", "node-js", "Critical"), adv("4", "freetype", "High", "2.14.0", release="13.0"),
        adv("5", "samba", "High", "4.0")], tool.linked(LIST), "13.1")
    assert [(r["name"], r["severity"], r["fixed"], r["ids"]) for r in rows] == [
        ("Node.js", "Critical", "", ["3"]), ("cURL", "High", "8.24.0", ["1", "2"])]
    assert rows[1]["url"] == tool.DEV + "basicnet/curl.html"


def test_the_real_build_list_has_links():
    assert len(tool.linked((tool.REPO / "docs/bygglista.md").read_text())) > 100
