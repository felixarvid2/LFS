"""MCP server: read-only access to systemd and the journal.

Every tool here only reads. Changing state (starting, stopping, enabling
units) belongs in a separate server whose actions go through polkit, so that
this one can be auto-approved.

Commands are run without a shell, with validated arguments, and all output is
passed through the redactor before it is returned to the agent.

Run as a stdio MCP server:  ai-mcp-systemd
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import logging.handlers
import os
import re
import subprocess
import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .redact import redact

TIMEOUT_SECONDS = 20
MAX_OUTPUT_BYTES = 2_000_000
MAX_MESSAGE_CHARS = 2000

UNIT_RE = re.compile(r"^[A-Za-z0-9:_.@\\-]{1,256}$")
SINCE_RE = re.compile(
    r"^(-?\d{1,4}\s?(s|sec|m|min|h|hour|hours|d|day|days|w|week|weeks)"
    r"|today|yesterday"
    r"|\d{4}-\d{2}-\d{2}(\s\d{2}:\d{2}(:\d{2})?)?)$")

UnitType = Literal["service", "socket", "timer", "mount", "automount", "target",
                   "path", "device", "slice", "scope", "swap"]
UnitState = Literal["active", "inactive", "failed", "activating", "deactivating",
                    "running", "exited", "dead", "waiting"]
Priority = Literal["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]

STATUS_PROPERTIES = (
    "Id", "Description", "LoadState", "ActiveState", "SubState", "UnitFileState",
    "UnitFilePreset", "FragmentPath", "DropInPaths", "Result", "ExecMainStatus",
    "ExecMainCode", "NRestarts", "MainPID", "ActiveEnterTimestamp",
    "InactiveEnterTimestamp", "StateChangeTimestamp", "MemoryCurrent", "CPUUsageNSec",
    "Requires", "Wants", "After", "TriggeredBy", "Triggers",
)

log = logging.getLogger("ai-mcp-systemd")


def _audit(tool: str, **args) -> None:
    """Record every tool call (journal and stderr, see _setup_logging)."""
    shown = {k: v for k, v in args.items() if v not in (None, False)}
    log.info("tool=%s args=%s", tool, json.dumps(shown, default=str))


READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)

server = MCPServer(
    "systemd",
    instructions=(
        "Read-only view of the local systemd system: units, their status, the "
        "journal and boot timing. Use it to diagnose problems. It cannot change "
        "anything; secrets in the output are replaced with [REDACTED]."),
)


def _run(argv: list[str]) -> str:
    """Run a command without a shell and return its stdout (decoded)."""
    env = {
        "PATH": "/usr/bin:/usr/sbin:/bin:/sbin",
        "LC_ALL": "C.UTF-8",
        "SYSTEMD_COLORS": "0",
        "SYSTEMD_PAGER": "",
        "SYSTEMD_URLIFY": "0",
        "SYSTEMD_LESS": "",
    }
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=TIMEOUT_SECONDS,
                              env=env, check=False)
    except FileNotFoundError as exc:
        raise ToolError(f"{argv[0]} is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{argv[0]} timed out after {TIMEOUT_SECONDS}s") from exc
    out = proc.stdout[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")
    # systemctl uses exit code 3 for "unit not active", which is not an error here.
    if proc.returncode not in (0, 3) and not out:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise ToolError(redact(err) or f"{argv[0]} failed with exit code {proc.returncode}")
    return out


def _check_unit(unit: str) -> str:
    if not UNIT_RE.match(unit) or unit.startswith("-"):
        raise ToolError(f"invalid unit name: {unit!r}")
    return unit


def _parse_unit_lines(text: str) -> list[dict]:
    units = []
    for line in text.splitlines():
        line = line.strip().lstrip("●*").strip()
        if not line:
            continue
        parts = line.split(None, 4)
        if len(parts) < 4:
            continue
        units.append({
            "unit": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
            "description": redact(parts[4]) if len(parts) > 4 else "",
        })
    return units


@server.tool(annotations=READ_ONLY)
def list_units(state: UnitState | None = None, unit_type: UnitType | None = None,
               include_inactive: bool = False) -> list[dict]:
    """List systemd units, optionally filtered by state and type.

    By default only loaded, active-or-failed units are listed; set
    include_inactive to also list inactive ones.
    """
    _audit("list_units", state=state, unit_type=unit_type, include_inactive=include_inactive)
    argv = ["systemctl", "list-units", "--plain", "--no-legend", "--no-pager"]
    if include_inactive:
        argv.append("--all")
    if state:
        argv.append(f"--state={state}")
    if unit_type:
        argv.append(f"--type={unit_type}")
    return _parse_unit_lines(_run(argv))


@server.tool(annotations=READ_ONLY)
def failed_units() -> list[dict]:
    """List units that are in the failed state. Start here when something is broken."""
    _audit("failed_units")
    return _parse_unit_lines(
        _run(["systemctl", "list-units", "--failed", "--all", "--plain",
              "--no-legend", "--no-pager"]))


@server.tool(annotations=READ_ONLY)
def unit_status(unit: str, log_lines: int = 20) -> dict:
    """Status of one unit: state, result, exit status, dependencies and its latest log lines."""
    _audit("unit_status", unit=unit, log_lines=log_lines)
    unit = _check_unit(unit)
    log_lines = max(0, min(log_lines, 200))
    text = _run(["systemctl", "show", "--no-pager",
                 "--property=" + ",".join(STATUS_PROPERTIES), "--", unit])
    props: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            props[key] = redact(value)
    if props.get("LoadState") == "not-found":
        raise ToolError(f"unit {unit} not found")
    result: dict = {"properties": props}
    if log_lines:
        result["recent_log"] = journal(unit=unit, lines=log_lines, priority="debug",
                                       since=None)
    return result


def _format_entry(entry: dict) -> dict:
    message = entry.get("MESSAGE", "")
    if isinstance(message, list):  # non-UTF-8 messages come as byte arrays
        message = bytes(message).decode("utf-8", "replace")
    if len(message) > MAX_MESSAGE_CHARS:
        message = message[:MAX_MESSAGE_CHARS] + " …[truncated]"
    ts = entry.get("__REALTIME_TIMESTAMP")
    when = (_dt.datetime.fromtimestamp(int(ts) / 1e6, _dt.timezone.utc).isoformat(timespec="seconds")
            if ts else None)
    return {
        "time": when,
        "priority": int(entry["PRIORITY"]) if str(entry.get("PRIORITY", "")).isdigit() else None,
        "unit": entry.get("_SYSTEMD_UNIT") or entry.get("UNIT"),
        "identifier": entry.get("SYSLOG_IDENTIFIER"),
        "pid": entry.get("_PID"),
        "message": redact(str(message)),
    }


@server.tool(annotations=READ_ONLY)
def journal(unit: str | None = None, priority: Priority = "info",
            since: str | None = "-1h", lines: int = 100, boot: int = 0,
            grep: str | None = None, kernel: bool = False) -> list[dict]:
    """Read the systemd journal, newest entries last.

    unit: only this unit; priority: this level and more severe; since: e.g.
    "-30min", "-2h", "today", "2026-12-09 08:00"; boot: 0 = current boot,
    -1 = previous boot; grep: regular expression on the message;
    kernel: only kernel messages (like dmesg).
    """
    _audit("journal", unit=unit, priority=priority, since=since, lines=lines, boot=boot, grep=grep, kernel=kernel)
    lines = max(1, min(lines, 500))
    if not -50 <= boot <= 0:
        raise ToolError("boot must be between -50 and 0")
    argv = ["journalctl", "--no-pager", "--output=json", f"--lines={lines}",
            f"--priority={priority}", f"--boot={boot}"]
    if unit:
        argv.append(f"--unit={_check_unit(unit)}")
    if since:
        if not SINCE_RE.match(since.strip()):
            raise ToolError(f"unsupported 'since' value: {since!r}")
        argv.append(f"--since={since.strip()}")
    if grep:
        if len(grep) > 200:
            raise ToolError("grep pattern too long")
        argv.append(f"--grep={grep}")
    if kernel:
        argv.append("--dmesg")
    entries = []
    for line in _run(argv).splitlines():
        try:
            entries.append(_format_entry(json.loads(line)))
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return entries


@server.tool(annotations=READ_ONLY)
def boot_performance(top: int = 15) -> dict:
    """How long the last boot took, and the units that took longest to start."""
    _audit("boot_performance", top=top)
    top = max(1, min(top, 50))
    summary = _run(["systemd-analyze", "time", "--no-pager"]).strip()
    blame = []
    for line in _run(["systemd-analyze", "blame", "--no-pager"]).splitlines()[:top]:
        parts = line.split()
        if len(parts) >= 2:
            blame.append({"time": " ".join(parts[:-1]), "unit": parts[-1]})
    return {"summary": summary, "slowest_units": blame}


@server.tool(annotations=READ_ONLY)
def system_state() -> dict:
    """Overall state (running/degraded/...), number of failed units, host and kernel."""
    _audit("system_state")
    state = _run(["systemctl", "is-system-running"]).strip()
    uname = os.uname()
    return {
        "system_state": state,
        "failed_units": len(failed_units()),
        "hostname": uname.nodename,
        "kernel": uname.release,
    }


def _setup_logging(syslog_socket: str = "/dev/log") -> None:
    """Send the audit lines to stderr and, when available, to the journal.

    goose (verified with 1.62.0) reads an MCP server's stderr into memory and
    only shows it if the server dies, so stderr alone never reaches the
    journal. Lines written to the syslog socket do: journald files them under
    the unit the process runs in (`journalctl -u ai-goose`).
    """
    fmt = logging.Formatter("ai-mcp-systemd: %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if os.path.exists(syslog_socket):  # absent in containers: stderr only
        try:
            handlers.append(logging.handlers.SysLogHandler(address=syslog_socket))
        except OSError:
            pass
    for handler in handlers:
        handler.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)


def main() -> None:
    _setup_logging()
    server.run()


if __name__ == "__main__":
    main()
