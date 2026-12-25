#!/usr/bin/env python3
"""Läser kommandona ur LFS- och BLFS-boken (HTML).

    bok.py SIDA.html...      skriver kommandoblocken, numrerade

Varje <pre class="userinput"> och <pre class="root"> är ett block. Blocken
kommer i bokens ordning, precis som de står. Vilka som körs, och vad som
ändras, bestäms i lfs.py och blfs.py.
"""
import re
import sys
from html.parser import HTMLParser
from pathlib import Path


class Sida(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.block: list[tuple[str, str]] = []
        self.titel = ""
        self._klass: str | None = None
        self._text: list[str] = []
        self._h1 = False
        # Senaste rubriken eller stycket före blocket: visar vad det är till för.
        self._fore: list[str] = []
        self.fore: list[str] = []
        self.lankar: list[tuple[str, str]] = []
        self._a: str | None = None
        self._atext: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "pre" and a.get("class") in ("userinput", "root"):
            self._klass, self._text = a["class"], []
        elif tag in ("h1", "h2") and not self.titel.strip():
            self._h1 = True
        elif tag == "p":
            self._fore = []
        elif tag == "a" and a.get("href"):
            self._a, self._atext = a["href"], []

    def handle_endtag(self, tag):
        if tag == "pre" and self._klass:
            self.block.append((self._klass, "".join(self._text).strip("\n")))
            self.fore.append(" ".join("".join(self._fore).split()))
            self._klass = None
        elif tag in ("h1", "h2"):
            self._h1 = False
        elif tag == "a" and self._a:
            self.lankar.append((self._a, " ".join("".join(self._atext).split())))
            self._a = None

    def handle_data(self, data):
        if self._klass:
            self._text.append(data)
            return
        if self._h1:
            self.titel += data
        if self._a:
            self._atext.append(data)
        self._fore.append(data)


def html(path: str | Path, del_: str = "") -> str:
    """Sidans HTML, eller bara avsnittet (sect2) med id=del_."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if not del_:
        return text
    start = [m.start() for m in re.finditer(r'<div class="sect2"', text)] + [len(text)]
    for a, b in zip(start, start[1:]):
        if re.search(rf'id="{re.escape(del_)}"', text[a:a + 600]):
            return text[a:b]
    raise SystemExit(f"{path}: avsnittet {del_} finns inte")


def las(path: str | Path, del_: str = "") -> Sida:
    s = Sida()
    s.feed(html(path, del_))
    s.titel = re.sub(r"\s+", " ", s.titel).strip()
    return s


def main() -> None:
    for p in sys.argv[1:]:
        s = las(p)
        print(f"##### {Path(p).stem}: {s.titel}")
        for i, (klass, text) in enumerate(s.block):
            print(f"[{i}{'r' if klass == 'root' else ''}] {text}")


if __name__ == "__main__":
    main()
