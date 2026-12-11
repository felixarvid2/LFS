"""BIOS updates from the laptop's maker: is there a newer one than the installed?

    ai-firmware                 what was found at the last check
    ai-firmware fetch           look now (network; ai-firmware.timer does it weekly)

LVFS (fwupd) has no BIOS for the Legion 5 15AHP10: its ESRT GUID is shared
with another Lenovo model there, whose versions are much lower. Lenovo
publishes every model's updates in a catalog for its Windows update tools,
download.lenovo.com/catalog/<machine type>_Win11.xml. The "BIOS UEFI" entry
names a descriptor with the version and date, and a readme with the changes
and CVE numbers. That is read here and compared with the BIOS version the
firmware reports in /sys/class/dmi/id. Nothing is downloaded or flashed:
Lenovo ships the update as a Windows program, see docs/vardag.md#firmware.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

STORE = Path("/var/lib/ai-firmware/firmware.json")
DMI = Path("/sys/class/dmi/id")
CATALOG = "https://download.lenovo.com/catalog/{mt}_Win11.xml"
HOST = "download.lenovo.com"
TIMEOUT = 60
MAX_BYTES = 4 << 20
MAX_NOTES = 4000
USER_AGENT = "ai-native-lfs firmware check"
# Lenovo's consumer BIOS versions: four letters or digits, a number, WW
# (RGCN36WW). The four characters name the BIOS line of one board.
VERSION = re.compile(r"^([A-Z0-9]{4})(\d{2,3})WW$")
CVE = re.compile(r"\bCVE-\d{4}-\d{4,}\b")
# Lenovo's Severity: 1 critical, 2 recommended, 3 optional.
SEVERITY = {"1": "critical", "2": "recommended", "3": "optional"}


class FirmwareError(Exception):
    pass


def store_path() -> Path:
    return Path(os.environ.get("AI_FIRMWARE", STORE))


def _dmi(name: str, dmi: Path = DMI) -> str:
    try:
        return (dmi / name).read_text().strip()
    except OSError:
        return ""


def this_machine(dmi: Path = DMI) -> dict:
    """Maker, machine type (Lenovo puts it in product_name, e.g. 83M0), and
    the installed BIOS. None of it identifies the single laptop."""
    return {"vendor": _dmi("sys_vendor", dmi), "machine_type": _dmi("product_name", dmi),
            "model": _dmi("product_version", dmi), "bios_version": _dmi("bios_version", dmi),
            "bios_date": _dmi("bios_date", dmi)}


def newer(installed: str, latest: str) -> bool | None:
    """True if latest is a later BIOS of the same line; None if they cannot
    be compared (another line, or not Lenovo's format)."""
    a, b = VERSION.match(installed or ""), VERSION.match(latest or "")
    if not a or not b or a.group(1) != b.group(1):
        return None
    return int(b.group(2)) > int(a.group(2))


def _get(url: str, opener) -> bytes:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != HOST:
        raise FirmwareError(f"refusing {url}: only https://{HOST}/ is read")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener(req, timeout=TIMEOUT) as resp:
        final = getattr(resp, "geturl", lambda: url)()
        if urllib.parse.urlsplit(final).hostname != HOST:
            raise FirmwareError(f"{url} was redirected to {final}")
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise FirmwareError(f"{url} is larger than {MAX_BYTES >> 20} MB")
    return body


def _xml(body: bytes, url: str) -> ET.Element:
    if b"<!DOCTYPE" in body[:4096] or b"<!ENTITY" in body:
        raise FirmwareError(f"{url}: unexpected DTD")
    try:
        return ET.fromstring(body.lstrip(b"\xef\xbb\xbf"))
    except ET.ParseError as e:
        raise FirmwareError(f"{url}: {e}") from None


def bios_entry(catalog: bytes, url: str = "") -> str | None:
    """The descriptor URL of the catalog's BIOS package, or None."""
    for pkg in _xml(catalog, url).iter("package"):
        if (pkg.findtext("category") or "").strip().upper() == "BIOS UEFI":
            return (pkg.findtext("location") or "").strip() or None
    return None


def describe(descriptor: bytes, url: str = "") -> dict:
    root = _xml(descriptor, url)
    severity = root.find("Severity")
    readme = root.find("Files/Readme/File/Name")
    installer = root.find("Files/Installer/File/Name")
    out = {"version": (root.get("version") or "").strip(),
           "date": (root.findtext("ReleaseDate") or "").strip(),
           "severity": SEVERITY.get(severity.get("type", "") if severity is not None else "", ""),
           "title": (root.findtext("Title/Desc") or "").strip()}
    base = url.rsplit("/", 1)[0] + "/" if url else ""
    if readme is not None and (readme.text or "").strip():
        out["readme"] = base + readme.text.strip()
    if installer is not None and (installer.text or "").strip():
        out["installer"] = base + installer.text.strip()
    if not VERSION.match(out["version"]):
        raise FirmwareError(f"{url}: unexpected BIOS version {out['version']!r}")
    return out


def notes(readme: str) -> dict:
    """The changes and CVE numbers from Lenovo's readme."""
    text = readme.replace("\r\n", "\n")
    start = text.find("Summary of changes")
    end = text.find("Trademarks", start if start >= 0 else 0)
    part = text[start:end if end > start else None] if start >= 0 else ""
    part = re.sub(r"\n{3,}", "\n\n", part).strip()
    return {"changes": part[:MAX_NOTES], "cves": sorted(set(CVE.findall(text)))}


def fetch(store: Path | None = None, dmi: Path = DMI, opener=urllib.request.urlopen,
          now: _dt.datetime | None = None) -> dict:
    """Look up the newest BIOS for this machine type and save what was found."""
    store = store or store_path()
    machine = this_machine(dmi)
    data = {"fetched": (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds"),
            "vendor": machine["vendor"], "machine_type": machine["machine_type"],
            "model": machine["model"], "installed": machine["bios_version"], "latest": None,
            "supported": False}
    mt = machine["machine_type"]
    if machine["vendor"].upper() == "LENOVO" and re.fullmatch(r"[0-9A-Z]{4}", mt or ""):
        data["supported"] = True
        url = CATALOG.format(mt=mt)
        data["source"] = url
        location = bios_entry(_get(url, opener), url)
        if location is None:
            raise FirmwareError(f"no BIOS package in {url}: has the catalog changed?")
        latest = describe(_get(location, opener), location)
        if latest.get("readme"):
            try:
                latest.update(notes(_get(latest["readme"], opener).decode("utf-8", "replace")))
            except (OSError, FirmwareError) as e:
                latest["notes_error"] = str(e)[:200]
        data["latest"] = latest
    _save(store, data)
    return data


def _save(store: Path, data: dict) -> None:
    store.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=store.parent, prefix=".firmware.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, store)
    except BaseException:
        os.unlink(tmp)
        raise


def load(store: Path | None = None) -> dict | None:
    try:
        return json.loads((store or store_path()).read_text())
    except (OSError, ValueError):
        return None


def age_days(data: dict, now: _dt.datetime | None = None) -> float | None:
    try:
        fetched = _dt.datetime.fromisoformat(data["fetched"])
    except (KeyError, TypeError, ValueError):
        return None
    return ((now or _dt.datetime.now(_dt.timezone.utc)) - fetched).total_seconds() / 86400


def status(data: dict | None, dmi: Path = DMI) -> dict:
    """The last check, against the BIOS installed now (a BIOS update since
    the check counts at once)."""
    installed = this_machine(dmi)["bios_version"] or (data or {}).get("installed", "")
    latest = (data or {}).get("latest") or {}
    return {"checked": (data or {}).get("fetched"), "supported": bool((data or {}).get("supported")),
            "installed": installed, "latest": latest.get("version"),
            "update": newer(installed, latest.get("version", "")) if latest else None,
            "date": latest.get("date"), "severity": latest.get("severity"),
            "cves": latest.get("cves", []), "changes": latest.get("changes", ""),
            "installer": latest.get("installer"), "readme": latest.get("readme")}


def text(s: dict) -> str:
    if not s["checked"]:
        return "not checked yet: sudo systemctl start ai-firmware"
    if not s["supported"]:
        return (f"BIOS {s['installed']}: only Lenovo's catalog is known, so updates are "
                "not looked for on this machine")
    lines = [f"BIOS {s['installed']}, newest from Lenovo {s['latest']} ({s['date']}), "
             f"checked {s['checked']}"]
    if s["update"]:
        lines.append(f"update available ({s['severity'] or 'no severity given'})"
                     + (f", fixes {', '.join(s['cves'])}" if s["cves"] else ""))
        lines.append("Lenovo ships it as a Windows program: see docs/vardag.md#firmware")
        if s["readme"]:
            lines.append(f"readme: {s['readme']}")
    elif s["update"] is None:
        lines.append("the versions cannot be compared (another BIOS line?)")
    else:
        lines.append("up to date")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-firmware", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("fetch", help="look up the newest BIOS now (network)")
    args = p.parse_args(argv)
    try:
        data = fetch() if args.cmd == "fetch" else load()
    except (OSError, FirmwareError) as e:
        print(f"ai-firmware: {e}", file=sys.stderr)
        return 1
    s = status(data)
    print(json.dumps(s, indent=1) if args.json else text(s))
    return 0


if __name__ == "__main__":
    sys.exit(main())
