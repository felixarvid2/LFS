"""ai-firmware: Lenovo's catalog, the BIOS descriptor and readme, and the
health finding. The files below have the shape of the real ones for the
Legion 5 15AHP10 (83M0), fetched 2026-12-11, cut down."""

import datetime as dt
import io
import json
from pathlib import Path

import pytest

from ai_agent import firmware, health

CATALOG = b"""\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?><packages count="2">
  <package>
    <location>https://download.lenovo.com/consumer/mobiles/17y5037f0fcbgyh0_83m0_11_25_2_.xml</location>
    <category>Audio</category>
  </package>
  <package>
    <location>https://download.lenovo.com/consumer/mobiles/rgcn36ww_2_.xml</location>
    <category>BIOS UEFI</category>
    <checksum type="sha256">00</checksum>
  </package>
</packages>"""

DESCRIPTOR = b"""<?xml version="1.0" encoding="utf-8"?>
<Package name="BIOS_RGCN2" id="rgcn36ww" version="RGCN36WW" hide="False">
  <Title default="EN"><Desc id="EN">BIOS Update Utility - 11</Desc></Title>
  <Severity type="2" />
  <ReleaseDate>2026-09-24</ReleaseDate>
  <Files>
    <Installer><File><Name>rgcn36ww.exe</Name></File></Installer>
    <Readme default="EN"><File id="EN"><Name>rgcn36ww.txt</Name></File></Readme>
  </Files>
</Package>"""

README = b"""Flash BIOS update - Flash from Operating System version for Legion 5 15AHP10

Version RGCN36WW

Installing the package in Windows.
1.  Locate the file RGCN36WW.exe that has been downloaded.

Summary of changes
==================
BIOS Notification    :
3. Modified
  1) Optimize reclaim process to fix issue.
  2) Enhancement to address security vulnerability CVE-2026-6726,CVE-2026-6727.


Trademarks
==========
Lenovo is a trademark.
"""

BASE = "https://download.lenovo.com/"
FILES = {BASE + "catalog/83M0_Win11.xml": CATALOG,
         BASE + "consumer/mobiles/rgcn36ww_2_.xml": DESCRIPTOR,
         BASE + "consumer/mobiles/rgcn36ww.txt": README}
NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=dt.timezone.utc)


class Resp(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener(files=FILES, seen=None, redirect=None):
    def _open(req, timeout):
        url = req.full_url
        if seen is not None:
            seen.append(url)
        if url not in files:
            raise OSError(f"404 {url}")
        return Resp(files[url], redirect or url)
    return _open


@pytest.fixture
def dmi(tmp_path):
    d = tmp_path / "dmi"
    d.mkdir()
    for name, value in {"sys_vendor": "LENOVO", "product_name": "83M0",
                        "product_version": "Legion 5 15AHP10", "bios_version": "RGCN31WW",
                        "bios_date": "05/01/2026"}.items():
        (d / name).write_text(value + "\n")
    return d


def test_newer():
    assert firmware.newer("RGCN31WW", "RGCN36WW") is True
    assert firmware.newer("RGCN36WW", "RGCN36WW") is False
    assert firmware.newer("RGCN37WW", "RGCN36WW") is False
    assert firmware.newer("QJCN31WW", "RGCN36WW") is None      # another BIOS line
    assert firmware.newer("1.2.3", "RGCN36WW") is None


def test_fetch_reads_catalog_descriptor_and_readme(tmp_path, dmi):
    seen = []
    store = tmp_path / "state" / "firmware.json"
    data = firmware.fetch(store, dmi, opener(seen=seen), NOW)
    assert seen == list(FILES)                       # nothing else is fetched, no installer
    latest = data["latest"]
    assert latest["version"] == "RGCN36WW" and latest["date"] == "2026-09-24"
    assert latest["severity"] == "recommended"
    assert latest["cves"] == ["CVE-2026-6726", "CVE-2026-6727"]
    assert "Optimize reclaim" in latest["changes"] and "Trademarks" not in latest["changes"]
    assert latest["installer"] == BASE + "consumer/mobiles/rgcn36ww.exe"
    assert json.loads(store.read_text())["installed"] == "RGCN31WW"
    assert store.stat().st_mode & 0o777 == 0o644

    s = firmware.status(firmware.load(store), dmi)
    assert s["update"] is True
    assert "update available (recommended), fixes CVE-2026-6726" in firmware.text(s)


def test_only_lenovo_and_only_its_host(tmp_path, dmi):
    (dmi / "sys_vendor").write_text("ASUSTeK COMPUTER INC.\n")
    seen = []
    data = firmware.fetch(tmp_path / "f.json", dmi, opener(seen=seen), NOW)
    assert seen == [] and data["supported"] is False and data["latest"] is None

    (dmi / "sys_vendor").write_text("LENOVO\n")
    evil = dict(FILES)
    evil[BASE + "catalog/83M0_Win11.xml"] = CATALOG.replace(
        b"https://download.lenovo.com/consumer/mobiles/rgcn36ww_2_.xml",
        b"https://example.com/rgcn36ww_2_.xml")
    with pytest.raises(firmware.FirmwareError, match="only https://download.lenovo.com"):
        firmware.fetch(tmp_path / "f.json", dmi, opener(evil), NOW)
    with pytest.raises(firmware.FirmwareError, match="redirected"):
        firmware.fetch(tmp_path / "f.json", dmi, opener(redirect="https://example.com/x"), NOW)


def test_a_changed_catalog_is_an_error(tmp_path, dmi):
    files = dict(FILES)
    files[BASE + "catalog/83M0_Win11.xml"] = b"<packages count='0'></packages>"
    with pytest.raises(firmware.FirmwareError, match="no BIOS package"):
        firmware.fetch(tmp_path / "f.json", dmi, opener(files), NOW)
    files = dict(FILES)
    files[BASE + "catalog/83M0_Win11.xml"] = b'<!DOCTYPE x [<!ENTITY a "a">]><packages/>'
    with pytest.raises(firmware.FirmwareError, match="DTD"):
        firmware.fetch(tmp_path / "f.json", dmi, opener(files), NOW)


def test_a_missing_readme_still_gives_the_version(tmp_path, dmi):
    files = {k: v for k, v in FILES.items() if not k.endswith(".txt")}
    data = firmware.fetch(tmp_path / "f.json", dmi, opener(files), NOW)
    assert data["latest"]["version"] == "RGCN36WW" and "notes_error" in data["latest"]


def test_health_finding(tmp_path, dmi):
    store = tmp_path / "state" / "firmware.json"
    assert health.firmware(tmp_path / "absent" / "f.json", NOW, dmi) == []   # not installed
    store.parent.mkdir()
    assert [f["id"] for f in health.firmware(store, NOW, dmi)] == ["firmware:never"]

    firmware.fetch(store, dmi, opener(), NOW)
    [f] = health.firmware(store, NOW, dmi)
    assert f["id"] == "firmware:bios:RGCN36WW"                  # notified once per release
    assert f["severity"] == "warning"                           # it fixes CVEs
    assert "vardag.md#firmware" in f["detail"] and "without Windows" in f["ask"]

    (dmi / "bios_version").write_text("RGCN36WW\n")            # flashed since the check
    assert health.firmware(store, NOW, dmi) == []
    later = NOW + dt.timedelta(days=30)
    assert [f["id"] for f in health.firmware(store, later, dmi)] == ["firmware:stale"]


def test_without_a_security_fix_it_is_info(tmp_path, dmi):
    files = dict(FILES)
    files[BASE + "consumer/mobiles/rgcn36ww.txt"] = README.replace(
        b"  2) Enhancement to address security vulnerability CVE-2026-6726,CVE-2026-6727.\n", b"")
    store = tmp_path / "f.json"
    firmware.fetch(store, dmi, opener(files), NOW)
    [f] = health.firmware(store, NOW, dmi)
    assert f["severity"] == "info" and "security" not in f["title"]


def test_cli(tmp_path, dmi, monkeypatch, capsys):
    store = tmp_path / "f.json"
    monkeypatch.setenv("AI_FIRMWARE", str(store))
    monkeypatch.setattr(firmware, "DMI", dmi)
    assert firmware.main([]) == 0
    assert "not checked yet" in capsys.readouterr().out
    firmware.fetch(store, dmi, opener(), NOW)
    assert firmware.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)["latest"] == "RGCN36WW"
