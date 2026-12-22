"""pop-launcher plugin: `ai <question>` in the COSMIC launcher.

pop-launcher (the backend of COSMIC's launcher) starts the plugin once and
talks to it with one JSON value per line (serde's externally tagged enums):

  launcher -> plugin   {"Search": "ai varför …"}, {"Activate": 0}, "Interrupt",
                       "Exit", ...
  plugin -> launcher   {"Append": {...}}, "Finished", "Clear", "Close"

Every Search gets exactly one result back, without contacting the agent, so
typing stays fast. Activating it opens a terminal running `ai -i <question>`:
the answer streams there, tool approvals are asked there, and the
conversation can go on. The plugin never holds the ACP secret itself.

The terminal is $AI_TERMINAL (a command line ending in its "run this" flag,
e.g. "foot" or "kitty"), else the first of ai-terminal, cosmic-term, foot,
alacritty, kitty and xterm that is installed.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any, TextIO

PREFIX = re.compile(r"^\s*ai\s+", re.IGNORECASE)
TERMINALS = [["ai-terminal", "-e"], ["cosmic-term", "-e"], ["foot"], ["alacritty", "-e"], ["kitty"],
             ["xterm", "-e"]]
AI_COMMAND = "ai"


def terminal_command() -> list[str] | None:
    custom = os.environ.get("AI_TERMINAL")
    if custom:
        return shlex.split(custom)
    for term in TERMINALS:
        if shutil.which(term[0]):
            return term
    return None


def spawn(argv: list[str]) -> None:
    """Start argv detached from the launcher (own session, no pipes)."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True,
                     cwd=os.path.expanduser("~"))


def question_of(query: str) -> str:
    return PREFIX.sub("", query, count=1).strip()


class Plugin:
    def __init__(self, out: TextIO, run: Callable[[list[str]], None] = spawn,
                 terminal: Callable[[], list[str] | None] = terminal_command):
        self.out = out
        self.run = run
        self.terminal = terminal
        self.question = ""

    def send(self, msg: Any) -> None:
        self.out.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self.out.flush()

    def handle(self, req: Any) -> bool:
        """Handle one request. Returns False when the plugin should exit."""
        if req == "Exit":
            return False
        if isinstance(req, dict) and "Search" in req:
            self.search(req["Search"])
        elif isinstance(req, dict) and "Activate" in req:
            self.activate()
        # Interrupt, Close, Complete, Context, Quit: nothing to do.
        return True

    def search(self, query: str) -> None:
        self.question = question_of(query)
        if self.question:
            name, desc = "Ask the AI agent", self.question
        else:
            name, desc = "Ask the AI agent", "Type a question after “ai”"
        self.send({"Append": {"id": 0, "name": name, "description": desc,
                              "icon": {"Name": "dialog-question"}}})
        self.send("Finished")

    def activate(self) -> None:
        if not self.question:
            return
        term = self.terminal()
        if term is None:
            self.send({"Append": {"id": 0, "name": "No terminal found",
                                  "description": "Install ai-terminal or set AI_TERMINAL",
                                  "icon": {"Name": "dialog-error"}}})
            self.send("Finished")
            return
        self.run([*term, AI_COMMAND, "-i", "--", self.question])
        self.send("Close")


def main(inp: TextIO = sys.stdin, out: TextIO = sys.stdout) -> int:
    plugin = Plugin(out)
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not plugin.handle(req):
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
