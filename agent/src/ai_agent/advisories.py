"""Security advisories: which installed packages LFS and BLFS have warned about.

An LFS system has no distribution that ships security updates. Instead the
LFS and BLFS editors publish security advisories for the packages in the
books, at https://www.linuxfromscratch.org/advisories/. This module fetches
them, finds the version that fixes each one, and compares it with what lpkg
has installed (adopted LFS packages included).

`ai-advisories fetch` runs once a day as the user "ai" (ai-advisories.timer),
the only part with network access, and writes the parsed advisories to
/var/lib/ai-advisories/advisories.json. Matching needs no network: the
health check turns the matches into findings, and the agent reads them with
security_advisories in the packages MCP server.

An advisory is matched to a package by name. Its text is free-form, so the
fixing version is found with a few patterns ("update to foo-1.2.3 or later",
"should update to 1.2.3", "fixed in 6.12.113, 7.2.10 and 7.3"). A match is

    affected  the installed version is older than the fixing version
    check     no fixing version was found in the text (a setting, "the most
              recent version"), or the fix is a patch for the installed
              version, and the package was installed before the advisory
              was published: read it

    ai-advisories              matches against the installed packages
    ai-advisories --json       the same as JSON
    ai-advisories fetch        fetch and parse the advisories (network)
    ai-advisories show ID      the whole text of one advisory
    ai-advisories ack ID [why] you have dealt with it: stop showing it (root,
                               /etc/ai/advisories-acknowledged)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

URL = "https://www.linuxfromscratch.org/advisories/index.php"
STORE = Path("/var/lib/ai-advisories/advisories.json")
LPKG_DB = Path("/var/lib/lpkg/db.sqlite")
RECIPES = Path("/usr/src/ai-native-lfs/recipes")
# Advisories you have read and dealt with: one id per line, "#" starts a
# comment. In /etc/ai, which the agent cannot change.
ACKNOWLEDGED = Path("/etc/ai/advisories-acknowledged")
LFS_RELEASE = Path("/etc/lfs-release")
DEFAULT_RELEASE = "13.1"
TIMEOUT = 60
MAX_BYTES = 32 << 20
MAX_TEXT = 6000
USER_AGENT = "ai-native-lfs advisories check"
SEVERITIES = ("Critical", "High", "Medium", "Low")

# Advisory package names that differ from lpkg's names more than in case and
# punctuation (those are compared without, so "dbus" finds "d-bus"). The
# editors use both spellings of several packages over the years, so those go
# both ways, and the names docs/bygglista.md uses (e.g. xorg-libs) are here.
ALIASES: dict[str, tuple[str, ...]] = {
    "linux-kernel": ("linux",),
    "glib2": ("glib",),
    "node": ("nodejs",),
    "node-js": ("nodejs",),
    "fuse": ("fuse3",),
    "fuse3": ("fuse", "libfuse"),
    "httpd": ("apache-httpd", "httpd"),
    "ntfs": ("ntfs-3g",),
    "qt6": ("qt", "qt6"),
    "imagemagick": ("imagemagick",),
    "xorg-libraries": ("xorg-libs",),
    "freetype": ("freetype2",),
    "freetype2": ("freetype",),
    "libsoup": ("libsoup3",),
    "libsoup3": ("libsoup",),
    "tiff": ("libtiff",),
    "libtiff": ("tiff",),
    "udisks": ("udisks2",),
    "udisks2": ("udisks",),
    "rust": ("rustc",),
    "rustc": ("rust",),
    "lcms2": ("lcms", "little-cms"),
    "openjpeg": ("openjpeg2",),
}

# Names an advisory's text gives the package's version under.
NAMED_AS: dict[str, tuple[str, ...]] = {
    "spidermonkey": ("firefox",),   # "SpiderMonkey from Firefox-140.17.0esr"
}


class AdvisoryError(Exception):
    pass


def store_path() -> Path:
    return Path(os.environ.get("AI_ADVISORIES", STORE))


def db_path() -> Path:
    return Path(os.environ.get("LPKG_DB", LPKG_DB))


def ack_path() -> Path:
    return Path(os.environ.get("AI_ADVISORIES_ACK", ACKNOWLEDGED))


def acknowledged(path: Path | None = None) -> set[str]:
    try:
        text = (path or ack_path()).read_text()
    except OSError:
        return set()
    return {line.split("#", 1)[0].strip() for line in text.splitlines()} - {""}


def acknowledge(sa: str, note: str = "", path: Path | None = None,
                now: _dt.datetime | None = None) -> bool:
    """Add an advisory to the acknowledged ones; False if it already was."""
    path = path or ack_path()
    if not re.fullmatch(r"sa-\d+\.\d+-\d+", sa):
        raise AdvisoryError(f"not an advisory id: {sa!r} (e.g. sa-13.1-101)")
    if sa in acknowledged(path):
        return False
    day = (now or _dt.datetime.now(_dt.timezone.utc)).date().isoformat()
    note = re.sub(r"\s+", " ", note).strip()
    with open(path, "a") as f:
        if f.tell() == 0:
            f.write("# LFS/BLFS security advisories you have dealt with (ai-advisories ack).\n")
        f.write(f"{sa}  # {day}{': ' + note if note else ''}\n")
    return True


def recipes_path() -> Path:
    return Path(os.environ.get("LPKG_RECIPES", RECIPES))


# --- parsing ---------------------------------------------------------------------

ROW = re.compile(
    r"<tr><td>(sa-(\d+\.\d+)-\d+)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td></tr>"
    r"\s*<tr><td colspan='4'>(.*?)</td></tr>", re.S)
PATCH = re.compile(r"\.patch\b|\bapply (?:the|this) [^.]*\bpatch\b|\bupstream fixes patch\b", re.I)
CVE = re.compile(r"\b(?:CVE-\d{4}-\d{4,}|GHSA(?:-[0-9a-z]{4}){3})\b", re.I)
VERSION = r"\d+(?:\.\d+)+(?:[-.]?(?:esr|p\d+|\d+))*"
# "update to foo-1.2.3", "upgrade to Python 3.15.2", "update the stack to version 1.28.9"
UPDATE = re.compile(r"\b(?:update|upgrade|updating|upgrading)\b(?:[^.]|\.(?=\w))*?\bto\b(.{0,160})",
                    re.I | re.S)
FIXED_IN = re.compile(r"\bfixed in\b(.{0,200})", re.I | re.S)
PRIOR = re.compile(r"\b(?:prior to|before|older than)\b(.{0,40})", re.I | re.S)
# Where the version list after "to" ends.
STOP = re.compile(r"\bor later\b|\bas soon as\b|\busing\b|\binstructions\b|\(|;|\.(?:\s|$)", re.I)
NAME = r"(?:\d+-?)?[A-Za-z][\w+]*(?:[-.](?:[A-Za-z]|\d+[A-Za-z])[\w+]*)*"
PAIR = re.compile(r"(" + NAME + r")[- ](" + VERSION + ")")
# "polkit 128": a version without a dot, only right after the package's name.
PAIR_INT = re.compile(r"(" + NAME + r")[- ](\d+)\b(?![.\d])")


def _plain(fragment: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return re.sub(r"\s+", " ", text).strip()


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _chunks(pattern: re.Pattern, text: str) -> list[str]:
    out = []
    for m in pattern.finditer(text):
        tail = m.group(1)
        stop = STOP.search(tail)
        out.append(tail[:stop.start()] if stop else tail)
    return out


def _from_chunk(package: str, chunk: str) -> list[str]:
    """This package's versions in a piece of text: the ones written with its
    name, or else the bare ones (not those written with another package's
    name: "libfontenc-1.1.10 and libXfont2-2.0.10" for xorg-libraries)."""
    pairs = PAIR.findall(chunk)
    own = [v for name, v in pairs if _same_package(package, name)]
    others = {v for name, v in pairs if not _same_package(package, name)
              and _looks_like_package(name)}
    if own:
        return own + [v for v in re.findall(VERSION, chunk) if v not in others and v not in own]
    return [v for v in re.findall(VERSION, chunk) if v not in others]


def _first_sentence(text: str) -> str:
    m = re.search(r"\.(?:\s|$)", text)
    return text[:m.start()] if m else text


def fixed_versions(package: str, text: str) -> list[str]:
    """The versions that fix an advisory, from its text. Empty when the text
    names none (a patch, a command, "the most recent version")."""
    for pattern in (UPDATE, FIXED_IN, PRIOR):
        found = [v for chunk in _chunks(pattern, text) for v in _from_chunk(package, chunk)]
        if found:
            return list(dict.fromkeys(found))
    # "OpenSSL-4.0.3 fixes 14 security vulnerabilities", "In GLib 2.90.0 ... was fixed"
    first = _first_sentence(text)
    own = [v for name, v in PAIR.findall(first) + PAIR_INT.findall(first)
           if _same_package(package, name)]
    # "XZ Utils 5.8.4 fixes", "Firefox ESR 140.16 address"
    named = re.search(r"\b" + re.escape(package) + r"\b[A-Za-z ]{0,12}? (" + VERSION + ")",
                      first, re.I)
    if named:
        own.append(named.group(1))
    if own:
        return list(dict.fromkeys(own))
    # "Version 2.42.4 completes these fixes."
    for sentence in re.split(r"\.\s", text):
        if re.search(r"\bfix", sentence, re.I):
            m = re.search(r"\bversion (" + VERSION + ")", sentence, re.I)
            if m:
                return [m.group(1)]
    return []


def _looks_like_package(name: str) -> bool:
    return name.lower() not in ("version", "versions", "linux", "and", "to", "release")


def _same_package(package: str, name: str) -> bool:
    a, b = norm(package), norm(name)
    names = {a} | {norm(n) for n in ALIASES.get(package.lower(), ())
                   + NAMED_AS.get(package.lower(), ())}
    return b in names or (len(a) >= 3 and (b.startswith(a) or a.startswith(b)) and len(b) >= 3)


def parse(page: str) -> list[dict]:
    """The advisories in a result page of the advisories application."""
    out = []
    for sa, release, package, date, severity, body in ROW.findall(page):
        package, text = _plain(package), _plain(body)
        severity = _plain(severity).capitalize()
        out.append({
            "id": sa, "release": release, "package": package, "date": _plain(date),
            "severity": severity if severity in SEVERITIES else "High",
            "fixed": fixed_versions(package, text),
            "patch": bool(PATCH.search(text)),
            "refs": list(dict.fromkeys(m.upper() for m in CVE.findall(text)))[:40],
            "text": text[:MAX_TEXT],
        })
    return out


# --- fetching ------------------------------------------------------------------

def _release_key(release: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", release)[:2])


def installed_release(path: Path = LFS_RELEASE) -> str:
    """The LFS book the system was built from: /etc/lfs-release says e.g.
    "13.1-systemd"."""
    try:
        m = re.match(r"\s*(\d+\.\d+)", path.read_text())
    except OSError:
        m = None
    return os.environ.get("AI_LFS_RELEASE") or (m.group(1) if m else DEFAULT_RELEASE)


def fetch_page(url: str = URL, opener=urllib.request.urlopen) -> str:
    """Every advisory, in one page (about 2 MB). The application is a form."""
    data = urllib.parse.urlencode({"stype": "all", "desc": "true", "submit": "Search"}).encode()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    with opener(req, timeout=TIMEOUT) as resp:
        body = resp.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise AdvisoryError(f"the advisories page is larger than {MAX_BYTES >> 20} MB")
    return body.decode("utf-8", errors="replace")


def fetch(store: Path | None = None, release: str | None = None, opener=urllib.request.urlopen,
          now: _dt.datetime | None = None) -> dict:
    """Fetch, keep the advisories of the installed book and later books, and
    save them. An empty result is an error: the page has changed."""
    store = store or store_path()
    release = release or installed_release()
    advisories = parse(fetch_page(opener=opener))
    if not advisories:
        raise AdvisoryError(f"no advisories found in {URL}: has the page changed?")
    keep = [a for a in advisories if _release_key(a["release"]) >= _release_key(release)]
    data = {"fetched": (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds"),
            "source": URL, "release": release, "advisories": keep}
    store.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=store.parent, prefix=".advisories.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, store)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return data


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


# --- matching ------------------------------------------------------------------

def version_key(version: str) -> tuple[int, ...]:
    """Numbers only: "7.1.2-37" → (7, 1, 2, 37). SQLite's tarball numbering
    (lpkg has "3530400") is read as 3.53.4."""
    if re.fullmatch(r"3\d{6}", version):
        return (3, int(version[1:3]), int(version[3:5]), int(version[5:]))
    return tuple(int(n) for n in re.findall(r"\d+", version))


def _keys(installed: str, fixed: list[str]) -> tuple[tuple, list[tuple[tuple, str]]]:
    """The installed version's key, and the fixing versions comparable with
    it ("polkit 128" against 127 is fine, "expat-282" against 2.8.3 is a typo
    in the advisory), sorted."""
    have = version_key(installed)
    keys = sorted((k, v) for k, v in ((version_key(v), v) for v in fixed)
                  if k and (len(k) == 1) == (len(have) == 1))
    return have, keys


def is_fixed(installed: str, fixed: list[str]) -> bool | None:
    """Whether the installed version has the fix. One fixing version: "update
    to 2.11.0 or later". Several, one per stable series (the kernel's "6.12.113,
    7.2.10 and 7.3"): the one of the installed series counts. A series the
    advisory does not name is affected below all of them and fixed above all
    of them; in between, only a person can tell. None when it cannot be told."""
    have, keys = _keys(installed, fixed)
    if not have or not keys:
        return None
    series = [k for k, _ in keys if k[:2] == have[:2]]
    if series:
        return have >= series[0]
    if len(keys) == 1 or have < keys[0][0]:
        return have >= keys[0][0]
    if have > keys[-1][0]:
        return True
    return None


def fixing_version(installed: str, fixed: list[str]) -> str | None:
    """The fixing version that matters for the installed one: the one of its
    series, or else the next one above it."""
    have, keys = _keys(installed, fixed)
    series = [v for k, v in keys if k[:2] == have[:2]]
    if series:
        return series[0]
    return next((v for k, v in keys if k > have), None)


def installed_packages(db: Path | None = None) -> list[dict]:
    db = db or db_path()
    if not db.is_file():
        return []
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT name, version, installed_at, adopted FROM packages").fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def recipe_versions(recipes: Path | None = None) -> dict[str, str]:
    """name → version of every recipe (git pull in /usr/src/ai-native-lfs
    brings new ones, e.g. security updates of LFS packages)."""
    recipes = recipes or recipes_path()
    out = {}
    for f in sorted(recipes.glob("*/recipe.toml")):
        try:
            pkg = tomllib.loads(f.read_text())["package"]
            out[pkg["name"]] = pkg["version"]
        except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError):
            continue
    return out


def candidates(package: str, installed: dict[str, dict]) -> list[dict]:
    names = (package,) + ALIASES.get(package.lower(), ())
    wanted = {norm(n) for n in names}
    return [p for key, p in installed.items() if key in wanted]


def newer(version: str, than: str) -> bool:
    return version_key(version) > version_key(than)


def match(advisories: list[dict], packages: list[dict],
          recipes: dict[str, str] | None = None,
          acknowledged: set[str] | frozenset = frozenset()) -> list[dict]:
    """The advisories that concern an installed package, newest first. With
    the recipes, a match says whether a newer recipe has the fix. Advisories
    you have acknowledged (ai-advisories ack) are left out."""
    recipes = recipes or {}
    installed = {norm(p["name"]): p for p in packages}
    out = []
    for a in advisories:
        if a["id"] in acknowledged:
            continue
        for p in candidates(a["package"], installed):
            # An adopted package was registered after it was built from the
            # book, so its date says nothing about when it was built.
            installed_before = bool(p.get("adopted")) or \
                (p.get("installed_at") or "")[:10] <= a["date"]
            fixed = is_fixed(p["version"], a["fixed"])
            if fixed is False:
                status = "affected"
            elif fixed and not (a.get("patch") and installed_before and any(
                    version_key(v) == version_key(p["version"]) for v in a["fixed"])):
                continue
            elif not installed_before:
                continue  # installed after the advisory: presumably with the fix
            else:
                # No comparable fixing version, or a patch for the installed
                # version (glibc's upstream fixes): only a person can tell.
                status = "check"
            out.append({"id": a["id"], "package": p["name"], "installed": p["version"],
                        "fixed": a["fixed"], "fixed_in": fixing_version(p["version"], a["fixed"]),
                        "status": status, "severity": a["severity"],
                        "date": a["date"], "refs": a["refs"][:10],
                        "summary": a["text"][:300]})
            recipe = recipes.get(p["name"])
            if recipe and newer(recipe, p["version"]) and (
                    status == "check" or is_fixed(recipe, a["fixed"])):
                out[-1]["recipe"] = recipe
    out.sort(key=lambda m: (m["date"], m["id"]), reverse=True)
    return out


def matches(store: Path | None = None, db: Path | None = None) -> dict:
    data = load(store)
    if data is None:
        return {"fetched": None, "matches": [],
                "note": "no advisories fetched yet: ai-advisories.timer fetches them daily "
                        "(sudo systemctl start ai-advisories.service to fetch now)"}
    acked = acknowledged()
    return {"fetched": data.get("fetched"), "release": data.get("release"),
            "advisories": len(data.get("advisories", [])),
            "acknowledged": len(acked),
            "matches": match(data.get("advisories", []), installed_packages(db),
                             recipe_versions(), acked)}


def advisory(sa: str, store: Path | None = None) -> dict | None:
    data = load(store) or {}
    return next((a for a in data.get("advisories", []) if a["id"] == sa), None)


# --- command line ----------------------------------------------------------------

def _print(result: dict, out) -> None:
    if result.get("note"):
        print(result["note"], file=out)
        return
    print(f"{result['advisories']} advisories for LFS {result['release']} and later, "
          f"fetched {result['fetched']}", file=out)
    if not result["matches"]:
        print("No installed package is affected.", file=out)
    if result.get("acknowledged"):
        print(f"({result['acknowledged']} acknowledged in {ack_path()} are not shown)", file=out)
    for m in result["matches"]:
        fix = f" → {m['fixed_in']}" if m.get("fixed_in") else \
            (" → " + " / ".join(m["fixed"])) if m["fixed"] else ""
        what = "affected" if m["status"] == "affected" else "read it"
        how = f", recipe {m['recipe']}: sudo lpkg upgrade {m['package']}" if m.get("recipe") else ""
        print(f"{m['id']}  {m['severity']:<8} {m['package']} {m['installed']}{fix}  "
              f"({what}{how})", file=out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-advisories", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub.add_parser("fetch", help="fetch and parse the advisories (network)")
    show = sub.add_parser("show", help="the whole text of one advisory")
    show.add_argument("id", help="e.g. sa-13.1-161")
    ack = sub.add_parser("ack", help="you have dealt with an advisory: stop showing it (root)")
    ack.add_argument("id", help="e.g. sa-13.1-101")
    ack.add_argument("note", nargs="*", help="why, e.g. 'patch applied'")
    args = p.parse_args(argv)
    out = sys.stdout
    try:
        if args.cmd == "fetch":
            data = fetch()
            print(f"{len(data['advisories'])} advisories for LFS {data['release']} and later "
                  f"saved in {store_path()}", file=out)
            return 0
        if args.cmd == "ack":
            if advisory(args.id) is None:
                print(f"ai-advisories: note: {args.id} is not among the fetched advisories",
                      file=sys.stderr)
            added = acknowledge(args.id, " ".join(args.note))
            print(f"{args.id} {'acknowledged' if added else 'was already acknowledged'} "
                  f"in {ack_path()}", file=out)
            return 0
        if args.cmd == "show":
            a = advisory(args.id)
            if a is None:
                print(f"ai-advisories: no advisory {args.id}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(a, ensure_ascii=False, indent=1), file=out)
            else:
                print(f"{a['id']}  {a['package']}  {a['date']}  {a['severity']}\n", file=out)
                print(a["text"], file=out)
            return 0
        result = matches()
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1), file=out)
        else:
            _print(result, out)
        return 0
    except (AdvisoryError, OSError, sqlite3.Error) as exc:
        print(f"ai-advisories: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
