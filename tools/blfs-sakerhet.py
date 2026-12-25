#!/usr/bin/env python3
"""Vilka BLFS-paket i bygglistan har fått säkerhetsmeddelanden sedan boken kom?

Bygglistan länkar till den stabila boken, som inte ändras efter utgåvan.
Rättade versioner finns i utvecklingsboken. Skriptet jämför länkarna i
docs/bygglista.md med LFS- och BLFS-redaktörernas säkerhetsmeddelanden och
säger vilka paket som ska byggas därifrån, så att de blir rätt från början.
På det färdiga systemet sköter ai-advisories samma sak varje dag.

    python3 tools/blfs-sakerhet.py            hämta meddelandena och jämför
    python3 tools/blfs-sakerhet.py --fas 3    bara en fas i bygglistan

Kräver Python 3.11 och nätet, inget mer. Ändrar ingenting.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "agent/src"))

from ai_agent import advisories  # noqa: E402

STABLE = "https://www.linuxfromscratch.org/blfs/view/stable-systemd/"
DEV = "https://www.linuxfromscratch.org/blfs/view/systemd/"
LINK = re.compile(r"\[([^\]]+)\]\((" + re.escape(STABLE) + r"[^)\s]+)\)")
LEVELS = ["Critical", "High", "Medium", "Low"]


def key(name: str) -> str:
    """Bokens rubrik och meddelandets paketnamn, utan skiljetecken: Node.js
    och node-js, libjpeg-turbo och Libjpeg-Turbo."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def linked(text: str, phase: str | None = None) -> dict[str, tuple[str, str]]:
    """Paketen som bygglistan länkar till: {nyckel: (namn, adress)}."""
    if phase:
        parts = re.split(r"(?m)^## Fas (\d+)", text)
        text = dict(zip(parts[1::2], parts[2::2])).get(phase, "")
    out: dict[str, tuple[str, str]] = {}
    for name, url in LINK.findall(text):
        out.setdefault(key(name), (name, url))
    return out


def affected(found: list[dict], packages: dict[str, tuple[str, str]],
             release: str) -> list[dict]:
    """Ett meddelande för bokens version är skrivet efter den, så det gäller
    alltid bokens paket. Bara den nyaste rättade versionen är intressant."""
    out: dict[str, dict] = {}
    for a in found:
        name = key(a["package"])
        if a["release"] != release or name not in packages:
            continue
        title, url = packages[name]
        row = out.setdefault(name, {"name": title, "url": url.replace(STABLE, DEV),
                                    "severity": a["severity"], "fixed": "", "ids": []})
        row["ids"].append(a["id"])
        row["severity"] = min(row["severity"], a["severity"], key=lambda s: LEVELS.index(s)
                              if s in LEVELS else len(LEVELS))
        for v in a["fixed"]:
            if not row["fixed"] or advisories.newer(v, row["fixed"]):
                row["fixed"] = v
    return sorted(out.values(), key=lambda r: (LEVELS.index(r["severity"])
                                               if r["severity"] in LEVELS else 9, r["name"].lower()))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--fas", help="bara den här fasen i bygglistan, t.ex. 3")
    p.add_argument("--utgava", default="13.1", help="bokens version (13.1)")
    args = p.parse_args(argv)
    packages = linked((REPO / "docs/bygglista.md").read_text(), args.fas)
    if not packages:
        print("Inga BLFS-länkar där.", file=sys.stderr)
        return 2
    found = advisories.parse(advisories.fetch_page())
    if not found:
        print("Hittade inga säkerhetsmeddelanden: har sidan ändrats?", file=sys.stderr)
        return 2
    own = {key(n) for n in advisories.recipe_versions(REPO / "recipes")}
    rows = affected(found, packages, args.utgava)
    for r in rows:
        how = f"lpkg install {r['name'].lower()}" if key(r["name"]) in own else r["url"]
        print(f"{r['severity']:9} {r['name']:18} {r['fixed'] or 'läs meddelandet':16} "
              f"{how}  ({', '.join(r['ids'])})")
    print(f"\n{len(rows)} av {len(packages)} länkade paket: bygg den version som står här "
          "eller en nyare, från adressen på raden.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
