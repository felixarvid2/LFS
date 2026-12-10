"""Which programs still run old code after an update.

lpkg replaces a file by renaming the new version over it, so a program that
had the old libcrypto.so or its own binary open keeps running the old one:
it shows up as "(deleted)" in /proc/PID/maps. Until it is restarted it has
the bug or the security hole the update fixed.

`ai-restarts` finds those processes and groups them by systemd unit, with
what to do about each:

    restart   a system service the agent may restart (actions server)
    sudo      a system service only you may restart (sshd, dbus, ...)
    user      a service of your desktop session: systemctl --user restart
    logout    programs of a login session: log out and in
    reexec    systemd itself (PID 1): sudo systemctl daemon-reexec
    reboot    D-Bus, logind, the login screen: restart the computer

Reading other users' /proc/PID/maps takes root. ai-restarts.service runs it
in a sandbox before every health check and writes
/run/ai-restarts/report.json, which the health check reads.

    ai-restarts           what needs a restart (as root: every process)
    ai-restarts --json
    ai-restarts --save    write the report (ai-restarts.service)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path

PROC = Path("/proc")
REPORT = Path("/run/ai-restarts/report.json")
# Where updated programs and libraries live. Not /tmp, /dev/shm, memfd: and
# the like: those are deleted on purpose while in use.
WATCHED = ("/usr/", "/opt/", "/lib/", "/lib64/", "/bin/", "/sbin/")
MAX_FILES = 5
# Restarting these ends the session or the boot; a reboot is the way.
REBOOT_UNITS = ("dbus.service", "dbus-broker.service", "systemd-logind.service",
                "greetd.service", "display-manager.service", "polkit.service")
REBOOT_PREFIXES = ("cosmic-greeter", "getty@", "serial-getty@", "user@",
                   "systemd-journald")


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:     # gone, or not ours to read
        return ""


def deleted_files(pid_dir: Path) -> list[str]:
    """Files under WATCHED that the process maps or runs, deleted since."""
    found = []
    try:
        exe = os.readlink(pid_dir / "exe")
    except OSError:
        exe = ""
    for line in [exe] + _read(pid_dir / "maps").splitlines():
        if not line.endswith(" (deleted)"):
            continue
        path = line[line.find("/"):-len(" (deleted)")] if "/" in line else ""
        if path.startswith(WATCHED) and path not in found:
            found.append(path)
    return found


def unit_of(cgroup: str) -> tuple[str, str, int | None]:
    """(kind, unit, uid) from /proc/PID/cgroup (cgroup v2)."""
    path = ""
    for line in cgroup.splitlines():
        if line.startswith("0::"):
            path = line[3:]
    parts = [p for p in path.split("/") if p]
    uid = None
    for p in parts:
        m = re.fullmatch(r"user-(\d+)\.slice", p)
        if m:
            uid = int(m.group(1))
    if parts == ["init.scope"]:
        return "init", "init.scope", None
    if not parts:
        return "unknown", "", None
    last = parts[-1]
    if parts[0] != "user.slice":
        return "system", last, None
    if re.fullmatch(r"session-\w+\.scope", last):
        return "session", last, uid      # a login: tty, ssh, the desktop session
    manager = next((p for p in parts if p.startswith("user@")), None)
    if manager and last == "init.scope":
        return "user", manager, uid      # the user's own systemd
    return "user", last, uid             # the user's systemd (user@UID) and its units


def scan(proc: Path = PROC) -> list[dict]:
    """Processes running deleted files, one entry per unit."""
    units: dict[tuple[str, str, int | None], dict] = {}
    for pid_dir in proc.iterdir():
        if not pid_dir.name.isdigit():
            continue
        files = deleted_files(pid_dir)
        if not files:
            continue
        kind, unit, uid = unit_of(_read(pid_dir / "cgroup"))
        entry = units.setdefault((kind, unit, uid), {
            "unit": unit, "kind": kind, "uid": uid, "pids": [], "programs": [], "files": []})
        entry["pids"].append(int(pid_dir.name))
        comm = _read(pid_dir / "comm").strip()
        if comm and comm not in entry["programs"]:
            entry["programs"].append(comm)
        for f in files:
            if f not in entry["files"] and len(entry["files"]) < MAX_FILES:
                entry["files"].append(f)
    return sorted(units.values(), key=lambda e: (e["kind"], e["unit"]))


def advise(entries: list[dict], may_restart=None) -> list[dict]:
    """Add "action" to each entry. may_restart(unit) says whether the agent
    may restart a system service (the actions server's polkit policy)."""
    if may_restart is None:
        may_restart = _agent_may_restart
    for e in entries:
        unit = e["unit"]
        if e["kind"] == "init":
            e["action"] = "reexec"
        elif e["kind"] == "session":
            e["action"] = "logout"
        elif e["kind"] == "user":
            e["action"] = "logout" if unit.startswith("user@") else "user"
        elif e["kind"] == "system" and unit.endswith(".service"):
            if unit in REBOOT_UNITS or unit.startswith(REBOOT_PREFIXES):
                e["action"] = "reboot"
            else:
                e["action"] = "restart" if may_restart(unit) else "sudo"
        else:
            e["action"] = "reboot"
    return entries


def _agent_may_restart(unit: str) -> bool:
    try:
        from .mcp_actions import load_policy, may_restart
        return may_restart(unit, load_policy())
    except Exception:  # no policy installed: say "sudo", never more
        return False


def report(proc: Path = PROC, may_restart=None, now: _dt.datetime | None = None) -> dict:
    return {"checked": (now or _dt.datetime.now(_dt.timezone.utc)).isoformat(timespec="seconds"),
            "complete": os.geteuid() == 0,
            "units": advise(scan(proc), may_restart)}


def save(data: dict, path: Path | None = None) -> None:
    path = path or Path(os.environ.get("AI_RESTARTS_REPORT", REPORT))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".report.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load(path: Path | None = None) -> dict | None:
    try:
        return json.loads((path or Path(os.environ.get("AI_RESTARTS_REPORT", REPORT)))
                          .read_text())
    except (OSError, ValueError):
        return None


HOW = {
    "restart": "sudo systemctl restart {unit}   (or ask the agent)",
    "sudo": "sudo systemctl restart {unit}",
    "user": "systemctl --user restart {unit}   (as the user)",
    "logout": "log out and in again",
    "reexec": "sudo systemctl daemon-reexec",
    "reboot": "restart the computer",
}


def text(data: dict) -> str:
    lines = []
    if not data["complete"]:
        lines.append("(not root: only your own processes were checked)")
    if not data["units"]:
        lines.append("Nothing runs replaced files: no restart needed.")
    for e in data["units"]:
        who = f" (uid {e['uid']})" if e.get("uid") is not None else ""
        lines.append(f"{e['unit'] or '?'}{who}: {', '.join(e['programs'])} uses "
                     f"{', '.join(e['files'][:2])}{' …' if len(e['files']) > 2 else ''}")
        lines.append("    → " + HOW[e["action"]].format(unit=e["unit"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-restarts", description=__doc__.split("\n\n")[0])
    p.add_argument("--json", action="store_true")
    p.add_argument("--save", action="store_true", help="write /run/ai-restarts/report.json")
    args = p.parse_args(argv)
    data = report()
    if args.save:
        save(data)
    if args.json:
        print(json.dumps(data, indent=1))
    elif not args.save:
        print(text(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
