"""Printers and print jobs, read from CUPS with lpstat.

lpstat talks to cupsd over its socket (/run/cups/cups.sock), which works from
the agent's sandbox and from ai-health.service (PrivateNetwork=yes) alike. The
output is read in the C locale. Document titles are never read: lpstat -o
without -l shows only the job id, owner, size and time.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

SOCKET = Path("/run/cups/cups.sock")
TIMEOUT = 10

Run = Callable[[list[str]], subprocess.CompletedProcess]

PRINTER_RE = re.compile(
    r"^printer (?P<name>\S+) (?:is idle|now printing (?P<job>\S+?)\.|(?P<stopped>disabled))")
ACCEPT_RE = re.compile(r"^(?P<name>\S+) (?P<not>not )?accepting requests since .*$")
JOB_RE = re.compile(r"^(?P<id>\S+-\d+)\s+(?P<owner>\S*)\s+(?P<size>\d+)\s+(?P<when>\w{3} \w{3} .+)$")
# Field lines of lpstat -l -p, as opposed to the printer's status message.
FIELDS = ("Form mounted:", "Content types:", "Printer types:", "Description:", "Alerts:",
          "Location:", "Connection:", "Interface:", "On fault:", "After fault:",
          "Users allowed:", "Users denied:", "Forms allowed:", "Banner ", "Charset sets:",
          "Default pitch:", "Default page size:", "Default port settings:")


def installed() -> bool:
    return shutil.which("lpstat") is not None


def run(argv: list[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "LANG": "C", "LC_ALL": "C"}
    if "CUPS_SERVER" not in env and SOCKET.exists():
        env["CUPS_SERVER"] = str(SOCKET)
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, "", str(exc))


def parse_printers(text: str) -> list[dict]:
    """lpstat -l -p: one block per printer, its header line, then an indented
    status message (if any) and fields such as Alerts: and Description:."""
    printers: list[dict] = []
    for line in text.splitlines():
        m = PRINTER_RE.match(line)
        if m:
            state = "stopped" if m["stopped"] else "printing" if m["job"] else "idle"
            printers.append({"name": m["name"], "state": state, "printing": m["job"],
                             "message": None, "reasons": [], "description": None})
            continue
        if not printers or not line.startswith("\t") or line.startswith("\t\t"):
            continue
        field = line.strip()
        p = printers[-1]
        if field.startswith("Alerts:"):
            p["reasons"] = [r for r in field[7:].replace(",", " ").split() if r != "none"]
        elif field.startswith("Description:"):
            p["description"] = field[12:].strip() or None
        elif not field.startswith(FIELDS) and p["message"] is None:
            p["message"] = field if field != "reason unknown" else None
    return printers


def parse_accepting(text: str) -> dict[str, dict]:
    """lpstat -a: whether each queue takes new jobs, and why not."""
    out: dict[str, dict] = {}
    last = None
    for line in text.splitlines():
        m = ACCEPT_RE.match(line)
        if m:
            last = m["name"]
            out[last] = {"accepting": not m["not"], "reason": None}
        elif last and line.startswith("\t") and not out[last]["accepting"]:
            reason = line.strip()
            out[last]["reason"] = reason if reason != "reason unknown" else None
    return out


def _when(text: str) -> str | None:
    try:
        t = _dt.datetime.strptime(text.strip(), "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    return t.astimezone().isoformat(timespec="seconds")


def parse_jobs(text: str) -> list[dict]:
    """lpstat -o: queued and printing jobs, oldest first."""
    jobs = []
    for line in text.splitlines():
        m = JOB_RE.match(line)
        if m:
            printer, _, number = m["id"].rpartition("-")
            jobs.append({"id": m["id"], "printer": printer, "number": int(number),
                         "owner": m["owner"] or None, "size_bytes": int(m["size"]),
                         "submitted": _when(m["when"])})
    return jobs


def status(run: Run = run, have: Callable[[], bool] = installed) -> dict:
    """The whole picture: is CUPS there and running, the default printer, each
    printer's state and the jobs waiting."""
    if not have():
        return {"installed": False}
    sched = run(["lpstat", "-r"])
    running = sched.returncode == 0 and sched.stdout.strip() == "scheduler is running"
    if not running:
        return {"installed": True, "running": False, "printers": [], "jobs": []}
    default = run(["lpstat", "-d"]).stdout
    m = re.search(r"system default destination: (\S+)", default)
    printers = parse_printers(run(["lpstat", "-l", "-p"]).stdout)
    accepting = parse_accepting(run(["lpstat", "-a"]).stdout)
    jobs = parse_jobs(run(["lpstat", "-o"]).stdout)
    for p in printers:
        p.update(accepting.get(p["name"], {"accepting": None, "reason": None}))
        p["rejecting_reason"] = p.pop("reason")
        p["jobs"] = sum(1 for j in jobs if j["printer"] == p["name"])
        p["default"] = bool(m and m[1] == p["name"])
    return {"installed": True, "running": True, "default": m[1] if m else None,
            "printers": printers, "jobs": jobs}


def age_hours(iso: str | None, now: _dt.datetime | None = None) -> float | None:
    if not iso:
        return None
    try:
        t = _dt.datetime.fromisoformat(iso)
    except ValueError:
        return None
    now = now or _dt.datetime.now(_dt.timezone.utc).astimezone()
    return (now - t).total_seconds() / 3600
