"""ai-log-admin: the part of the program "Agentens logg" (agent/ai-log) that
needs root. The program itself runs as the user and starts this with pkexec;
each operation is its own polkit action (lfs.ainative.log.policy):

    ai-log-admin approvals           every tool and whether goose asks.
                                     Reads only; no password at the machine
    ai-log-admin diff ID             the diff of a change to a file that not
                                     everyone may read. Password
    ai-log-admin undo ID             put the file back. Password
    ai-log-admin approve TOOL=allow|never|ask ...
                                     standing approvals. Password

The answer is one JSON object on stdout, {"error": ...} if it failed. The
agent can never get here: it has no session to give a password in, and
99-ai-deny.rules refuses "ai" every action without a rule of its own.
"""

from __future__ import annotations

import json
import os
import pwd
import subprocess
import sys

from . import approvals, changes

CHOICES = {"allow": "always_allow", "never": "never_allow", "ask": None}
WORDS = {"always_allow": "allow", "never_allow": "never", "ask_before": "ask"}
USAGE = "usage: ai-log-admin approvals | diff ID | undo ID | approve TOOL=allow|never|ask ..."


def caller() -> str:
    """Who ran pkexec, for the record of changes."""
    uid = os.environ.get("PKEXEC_UID", "")
    try:
        return pwd.getpwuid(int(uid)).pw_name
    except (ValueError, KeyError):
        return "root"


def list_approvals() -> dict:
    choices = approvals.standing(approvals.read())
    mode = approvals.current_mode()
    tools = approvals.known_tools()
    names = {t.name for t in tools}
    return {
        "mode": mode,
        "tools": [{"name": t.name, "read_only": t.read_only, "description": t.description,
                   # What the user has chosen, and what happens without a choice
                   "choice": WORDS.get(choices.get(t.name, "")),
                   "asks": approvals.asks(t, mode)} for t in tools],
        "others": [{"name": n, "choice": WORDS[c]}
                   for n, c in sorted(choices.items()) if n not in names],
    }


def approve(pairs: list[str], run=subprocess.run) -> dict:
    wanted = {}
    for pair in pairs:
        tool, sep, word = pair.rpartition("=")
        if not sep or word not in CHOICES:
            raise approvals.ApprovalError(f"not TOOL=allow|never|ask: {pair!r}")
        wanted[tool] = CHOICES[word]
    if not wanted:
        raise approvals.ApprovalError("nothing to change")
    data = approvals.read()
    # Ours, or one that has a choice already (another extension's tool)
    known = {t.name for t in approvals.known_tools()} | set(approvals.standing(data))
    for tool, choice in wanted.items():
        if tool not in known:
            raise approvals.ApprovalError(f"no tool called {tool!r}")
        data = approvals.set_choice(data, tool, choice)
    approvals.write(data)
    # goose reads the file only when it starts.
    done = run(["systemctl", "try-restart", approvals.UNIT], check=False,
               capture_output=True, text=True)
    return {"saved": len(wanted), "restarted": done.returncode == 0}


def answer(argv: list[str]) -> dict:
    match argv:
        case ["approvals"]:
            return list_approvals()
        case ["diff", change_id]:
            changes.get(change_id)          # checks the id
            return {"diff": (changes.STORE / change_id / "diff").read_text(encoding="utf-8")}
        case ["undo", change_id]:
            info, rec = changes.undo(change_id, caller())
            return {"path": info["path"], "id": rec["id"]}
        case ["approve", *pairs]:
            return approve(pairs)
    raise approvals.ApprovalError(USAGE)


def main(argv: list[str] | None = None) -> int:
    try:
        reply = answer(sys.argv[1:] if argv is None else argv)
    except (changes.ChangeError, approvals.ApprovalError) as exc:
        reply = {"error": str(exc)}
    except OSError as exc:
        reply = {"error": f"{exc.filename or ''}: {exc.strerror}".lstrip(": ")}
    print(json.dumps(reply))
    return 1 if "error" in reply else 0


if __name__ == "__main__":
    sys.exit(main())
