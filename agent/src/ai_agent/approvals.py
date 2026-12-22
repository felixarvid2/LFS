"""ai-approvals: standing approvals for the agent's tools.

goose asks before a tool runs (modes approve and smart_approve), unless the
tool has a standing approval. Those live in goose's own file,
/var/lib/ai/.config/goose/permission.yaml, under "user": always_allow runs a
tool without asking, never_allow refuses it without asking. Answering `a`
(always) in `ai` adds a tool there; this command shows and changes the list.

    ai-approvals                       every tool, and whether goose asks
    sudo ai-approvals allow restart_service
    sudo ai-approvals never connect_network
    sudo ai-approvals ask restart_service      back to asking every time
    sudo ai-approvals reset                    remove every standing choice

Changes restart ai-goose.service, because goose reads the file only at
start (a conversation in progress ends). A standing approval is only about
asking: polkit still decides what a tool may do.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import os
import pwd
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import ConfigError, load_config

PERMISSIONS = Path(os.environ.get("AI_GOOSE_PERMISSIONS",
                                  "/var/lib/ai/.config/goose/permission.yaml"))
UNIT = "ai-goose.service"
USER = "user"            # goose's section for the user's own choices
LISTS = ("always_allow", "ask_before", "never_allow")
SERVERS = ("systemd", "packages", "network", "hardware", "snapshot", "actions", "changes")


class ApprovalError(Exception):
    pass


@dataclass
class Tool:
    name: str            # as goose knows it: <extension>__<tool>
    read_only: bool
    description: str


def known_tools() -> list[Tool]:
    """The tools of our MCP servers, named as goose names them."""
    import importlib
    tools = []
    for server in SERVERS:
        module = importlib.import_module(f".mcp_{server}", __package__)
        for t in asyncio.run(module.server.list_tools()):
            ro = bool(t.annotations and t.annotations.read_only_hint)
            first = (t.description or "").strip().splitlines()[0] if t.description else ""
            tools.append(Tool(f"{module.server.name}__{t.name}", ro, first))
    return tools


def resolve(name: str, tools: list[Tool]) -> str:
    """Accept 'actions__restart_service', 'restart_service', 'restart service'
    or 'actions: restart service' (as `ai` shows it)."""
    key = name.split(" · ")[0].strip().lower().replace(": ", "__").replace(" ", "_")
    names = [t.name for t in tools]
    if key in names:
        return key
    matches = [n for n in names if n.endswith("__" + key)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ApprovalError(f"{name!r} is ambiguous: {', '.join(matches)}")
    raise ApprovalError(f"no tool called {name!r}; see the list with: ai-approvals")


def read(path: Path | None = None) -> dict:
    path = path or PERMISSIONS
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    except PermissionError:
        raise ApprovalError(f"cannot read {path}: run with sudo") from None
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ApprovalError(f"{path} is not a goose permission file")
    return data


def standing(data: dict) -> dict[str, str]:
    """tool -> always_allow | never_allow | ask_before, from the user section."""
    out = {}
    for lst in LISTS:
        for tool in (data.get(USER) or {}).get(lst) or []:
            out[tool] = lst
    return out


def set_choice(data: dict, tool: str, choice: str | None) -> dict:
    """Put `tool` on one list of the user section (None: on none of them).
    Other sections (goose's smart_approve cache) are kept as they are."""
    section = {lst: [t for t in (data.get(USER) or {}).get(lst) or [] if t != tool]
               for lst in LISTS}
    if choice is not None:
        section[choice].append(tool)
    return {**data, USER: section}


def write(data: dict, path: Path | None = None) -> None:
    """Write as goose does: under its lock, atomically, owned by user ai."""
    path = path or PERMISSIONS
    path.parent.mkdir(parents=True, exist_ok=True)
    owner = _ai_ids()
    with open(path.with_suffix(".yaml.lock"), "a+") as lock:
        if owner:     # goose (user ai) opens the lock file for writing too
            os.fchown(lock.fileno(), *owner)
        fcntl.flock(lock, fcntl.LOCK_EX)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".permission.")
        try:
            with os.fdopen(fd, "w") as f:
                yaml.safe_dump(data, f, default_flow_style=False, sort_keys=True)
            os.chmod(tmp, 0o600)
            if owner:
                os.chown(tmp, *owner)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise


def _ai_ids() -> tuple[int, int] | None:
    if os.geteuid() != 0:
        return None
    try:
        pw = pwd.getpwnam("ai")
    except KeyError:
        return None
    return pw.pw_uid, pw.pw_gid


def asks(tool: Tool, mode: str) -> bool:
    """Whether goose asks before the tool, without a standing choice."""
    return not (mode == "auto" or (mode == "smart_approve" and tool.read_only))


def _default(tool: Tool, mode: str) -> str:
    if asks(tool, mode):
        return "asks"
    return "runs (mode auto)" if mode == "auto" else "runs (reads only)"


def current_mode() -> str:
    try:
        return load_config().goose.mode
    except ConfigError:
        return "approve"


def show(tools: list[Tool], data: dict, out=None) -> None:
    out = out or sys.stdout
    mode = current_mode()
    choices = standing(data)
    label = {"always_allow": "ALWAYS ALLOWED", "never_allow": "NEVER ALLOWED",
             "ask_before": "asks (set)"}
    width = max(len(t.name) for t in tools)
    print(f"goose mode: {mode}. Standing approvals in {PERMISSIONS}\n", file=out)
    for t in tools:
        state = label.get(choices.get(t.name, ""), _default(t, mode))
        kind = "reads  " if t.read_only else "changes"
        print(f"  {t.name:<{width}}  {kind}  {state}", file=out)
    others = sorted(set(choices) - {t.name for t in tools})
    for name in others:
        print(f"  {name:<{width}}  ?        {label[choices[name]]} (not one of ours)", file=out)


def _restart(no_restart: bool) -> None:
    if no_restart:
        print("ai-goose.service not restarted: the change applies from its next start")
        return
    subprocess.run(["systemctl", "try-restart", UNIT], check=False)
    print("ai-goose.service restarted (if it was running)")


DONE = {"allow": "runs without asking", "never": "is refused without asking",
        "ask": "asks every time"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-approvals",
                                description="standing approvals for the agent's tools")
    p.add_argument("--no-restart", action="store_true",
                   help="do not restart ai-goose.service after a change")
    sub = p.add_subparsers(dest="cmd")
    for cmd, text in (("allow", "run without asking"), ("never", "refuse without asking"),
                      ("ask", "ask every time (remove a standing choice)")):
        s = sub.add_parser(cmd, help=text)
        s.add_argument("tools", nargs="+")
    sub.add_parser("reset", help="remove every standing choice")
    sub.add_parser("list", help="every tool and whether goose asks (the default)")
    args = p.parse_args(argv)

    try:
        tools = known_tools()
        if args.cmd in (None, "list"):
            show(tools, read())
            return 0
        if os.geteuid() != 0:
            raise ApprovalError(f"changing approvals needs root: sudo ai-approvals {args.cmd} ...")
        data = read()
        if args.cmd == "reset":
            data = {**data, USER: {lst: [] for lst in LISTS}}
            print("every standing choice removed")
        else:
            choice = {"allow": "always_allow", "never": "never_allow", "ask": None}[args.cmd]
            for name in args.tools:
                tool = resolve(name, tools)
                data = set_choice(data, tool, choice)
                print(f"{tool}: {DONE[args.cmd]}")
        write(data)
        _restart(args.no_restart)
    except ApprovalError as exc:
        print(f"ai-approvals: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
