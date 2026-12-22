"""The health check: things on the system worth a look, found without a model.

`ai-health check --save` runs every hour as the user "ai" (ai-health.timer)
and writes /var/lib/ai-health/report.json. In the desktop session
`ai-health notify` (a systemd user unit, started when the report changes)
shows a notification for each new problem, with a button that asks the
agent about it. The applet in COSMIC's panel shows the same report, and the
agent can run the checks itself (health_check in the systemd MCP server).

Every check only reads. A finding has a stable id, so the same problem is
notified once, and again only if it went away and came back:

    {"id": "failed-unit:cups.service", "severity": "problem",
     "title": "cups.service has failed", "detail": "...", "ask": "..."}

Severities: "problem" and "warning" are notified, "info" is only listed.

    ai-health                 show the last report
    ai-health check [--save]  run the checks now (and save the report)
    ai-health notify          notify about new findings (desktop session)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import grp
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

from . import advisories, backup, firewall as _firewall, firmware as _firmware, flatpaks as _flatpaks
from . import disks as _disks, printers as _printers
from . import restarts as _restarts, snapshot
from .config import DEFAULT_CONFIG_PATH, ConfigError, load_config
from .launcher_plugin import terminal_command
from .redact import redact

REPORT = Path(os.environ.get("AI_HEALTH_REPORT", "/var/lib/ai-health/report.json"))
LPKG_DB = Path(os.environ.get("LPKG_DB", "/var/lib/lpkg/db.sqlite"))
RECIPES = Path(os.environ.get("LPKG_RECIPES", "/usr/src/ai-native-lfs/recipes"))
MODULES = (Path("/usr/lib/modules"), Path("/lib/modules"))
DISKS = ("/", "/boot/efi")
SYS = Path("/sys")
NEW_CONFIGS = (Path("/etc/ai/agent.toml.new"),
               Path("/var/lib/ai/.config/goose/config.yaml.new"))

SEVERITIES = ("problem", "warning", "info")
NOTIFIED = ("problem", "warning")
DISK_PROBLEM = 5          # percent free
DISK_WARNING = 10
BATTERY_INFO = 70         # percent of design capacity
CRASH_WINDOW = "-24h"
STALE_HOURS = 3           # an older report is shown as stale
MAX_TEXT = 400
RUN_TIMEOUT = 20
ENV = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8",
       "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": "", "SYSTEMD_URLIFY": "0"}

Run = Callable[[list[str]], subprocess.CompletedProcess]


def run(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=RUN_TIMEOUT,
                          env=ENV, check=False)


def run_in_session(argv: list[str]) -> subprocess.CompletedProcess:
    """With the session's environment (its D-Bus address)."""
    return subprocess.run(argv, capture_output=True, text=True, timeout=RUN_TIMEOUT,
                          check=False)


def finding(id: str, severity: str, title: str, detail: str = "", ask: str = "") -> dict:
    assert severity in SEVERITIES
    return {"id": id, "severity": severity, "title": redact(title)[:MAX_TEXT],
            "detail": redact(detail)[:MAX_TEXT], "ask": redact(ask)[:MAX_TEXT]}


# --- checks ------------------------------------------------------------------

def failed_units(run: Run = run) -> list[dict]:
    """Units in the failed state. A failed package job of the agent's
    (ai-lpkg-<name>-<time>.service, see changesd.py) is named as such."""
    proc = run(["systemctl", "list-units", "--failed", "--all", "--plain",
                "--no-legend", "--no-pager"])
    if proc.returncode != 0 and not proc.stdout.strip():
        raise RuntimeError(proc.stderr.strip() or f"systemctl failed ({proc.returncode})")
    out = []
    for line in proc.stdout.splitlines():
        parts = line.strip().lstrip("●*").split(None, 4)
        if len(parts) < 4:
            continue
        unit, description = parts[0], parts[4] if len(parts) > 4 else ""
        job = re.match(r"^ai-lpkg-(.+)-\d{8}-\d{6}\.service$", unit)
        if job:
            package = job.group(1).replace("_", "+")
            out.append(finding(
                f"failed-unit:{unit}", "problem", f"Installing {package} failed",
                f"The package job {unit} failed.",
                f"The package job {unit} (installing {package}) failed. "
                "Find out why with package_job and tell me how to fix it."))
        else:
            out.append(finding(
                f"failed-unit:{unit}", "problem", f"{unit} has failed", description,
                f"Why has {unit} failed, and how can it be fixed?"))
    return out


def disk_space(mounts: tuple[str, ...] = DISKS,
               statvfs: Callable[[str], os.statvfs_result] = os.statvfs) -> list[dict]:
    out = []
    for mount in mounts:
        try:
            st = statvfs(mount)
        except OSError:
            continue
        if not st.f_blocks:
            continue
        free = 100 * st.f_bavail / st.f_blocks
        gib = st.f_bavail * st.f_frsize / 1024 ** 3
        severity = ("problem" if free < DISK_PROBLEM else
                    "warning" if free < DISK_WARNING else None)
        if severity:
            out.append(finding(
                f"disk:{mount}", severity, f"{mount} is almost full",
                f"{gib:.1f} GiB ({free:.0f} %) free.",
                f"{mount} has only {free:.0f} % free. What takes up the space, and "
                "what can safely be removed? Old snapshots count too, and so do old "
                "package archives in /var/cache/lpkg (sudo lpkg clean --dry-run)."))
    return out


BTRFS_ERRORS = ("write_errs", "read_errs", "flush_errs", "corruption_errs", "generation_errs")


def btrfs(sys_dir: Path | None = None) -> list[dict]:
    """btrfs's error counters per device (/sys/fs/btrfs/<uuid>/devinfo/<id>/
    error_stats, readable by everyone). They only grow, until someone runs
    `btrfs device stats -z`. Checksum errors (corruption) mean damaged data:
    a problem. Read, write and flush errors are a warning: the disk had
    trouble, see its SMART health."""
    sys_dir = sys_dir or SYS
    out = []
    for stats in sorted((sys_dir / "fs/btrfs").glob("*/devinfo/*/error_stats")):
        try:
            text = stats.read_text()
        except OSError:
            continue
        counts = {}
        for line in text.splitlines():
            key, _, value = line.partition(" ")
            if key in BTRFS_ERRORS and value.strip().isdigit():
                counts[key] = int(value)
        bad = {k: v for k, v in counts.items() if v}
        if not bad:
            continue
        fs = stats.parents[2]
        label = _read_text(fs / "label") or fs.name[:8]
        devs = sorted(d.name for d in (fs / "devices").iterdir()) if (fs / "devices").is_dir() else []
        where = f"{label} ({', '.join(devs)})" if devs else label
        what = ", ".join(f"{v} {k.removesuffix('_errs')}" for k, v in bad.items())
        corrupt = bool(bad.get("corruption_errs") or bad.get("generation_errs"))
        out.append(finding(
            f"btrfs:{fs.name[:8]}:{stats.parent.name}:{sum(bad.values())}",
            "problem" if corrupt else "warning",
            f"The btrfs file system {label} has had errors",
            f"{where}: {what} errors since the counters were last reset. "
            + ("Checksums did not match: some data or metadata is damaged. " if corrupt else "")
            + "sudo btrfs scrub start -B / checks all of it, and sudo btrfs device stats / shows the counters.",
            f"btrfs reports {what} errors on {label}. What is damaged, and is the disk failing?"))
    return out


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


def _version_key(release: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", release.split("-")[0]))


def kernel(release: str | None = None, modules: tuple[Path, ...] = MODULES) -> list[dict]:
    """A restart is needed when the running kernel's modules are gone (lpkg
    removed them with the old kernel) or a newer kernel is installed."""
    release = release or os.uname().release
    installed: set[str] = set()
    for d in modules:
        try:
            installed.update(p.name for p in d.iterdir() if p.is_dir())
        except OSError:
            continue
    if not installed:
        return []
    if release not in installed:
        return [finding(
            "kernel:modules-gone", "problem", "Restart the computer",
            f"The running kernel {release} has no modules installed any more, so "
            "new hardware and drivers cannot load. A newer kernel is installed.",
            "The running kernel's modules are gone after a kernel update. What "
            "should I check before I restart?")]
    newest = max(installed, key=_version_key)
    if _version_key(newest) > _version_key(release):
        return [finding(
            f"kernel:newer:{newest}", "warning", "Restart to use the new kernel",
            f"Running {release}, installed {newest}.",
            f"Kernel {newest} is installed but {release} is running. Is everything "
            "ready for a restart (e.g. nvidia-open rebuilt for the new kernel)?")]
    return []


def _lpkg_rows(db: Path) -> list[sqlite3.Row]:
    if not db.is_file():
        return []
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT name, version, adopted, rebuild_with FROM packages ORDER BY name").fetchall()
    finally:
        conn.close()


def packages(db: Path = LPKG_DB, recipes: Path = RECIPES) -> list[dict]:
    """Packages that need a rebuild (as `lpkg needs-rebuild`), and one info
    finding for newer recipes (as available_updates in ai-mcp-packages)."""
    rows = _lpkg_rows(db)
    installed = {r["name"]: r["version"] for r in rows}
    out = []
    for r in rows:
        for dep, built in json.loads(r["rebuild_with"] or "{}").items():
            if installed.get(dep) != built:
                out.append(finding(
                    f"rebuild:{r['name']}:{dep}={installed.get(dep)}", "warning",
                    f"{r['name']} needs a rebuild",
                    f"Built against {dep} {built}, installed is {installed.get(dep)}.",
                    f"{r['name']} was built against {dep} {built}, but {dep} "
                    f"{installed.get(dep)} is installed. Rebuild it."))
    updates = []
    for r in rows:
        # Adopted packages (built by hand from the books) only when a recipe
        # exists, e.g. a security update of an LFS package.
        try:
            text = (recipes / r["name"] / "recipe.toml").read_text()
            version = tomllib.loads(text)["package"]["version"]
        except (OSError, tomllib.TOMLDecodeError, KeyError):
            continue
        if advisories.newer(version, r["version"]):
            updates.append(f"{r['name']} {r['version']} → {version}")
    if updates:
        out.append(finding(
            "updates:" + ",".join(sorted(u.split()[0] for u in updates)), "info",
            f"{len(updates)} package(s) have a newer recipe", ", ".join(updates),
            "Which packages have newer recipes, and which updates matter?"))
    return out


def snapshots(config: Path = Path(os.environ.get("AI_AGENT_CONFIG", DEFAULT_CONFIG_PATH)),
              check: Callable[[], object] = snapshot.check_layout,
              nested: Callable[[], list[str]] = snapshot.missing_nested) -> list[dict]:
    """With the agent installed and require_snapshot on, a broken snapshot
    layout stops every change the agent and lpkg make. /var/log and
    /var/cache as plain directories only cost space: info."""
    if not config.exists():
        return []
    try:
        if not load_config(config).changes.require_snapshot:
            return []
    except ConfigError as exc:
        return [finding("config:agent", "problem", "agent.toml has an error", str(exc),
                        "My /etc/ai/agent.toml has an error. What is wrong with it?")]
    try:
        check()
    except snapshot.SnapshotError as exc:
        return [finding(
            "snapshots:layout", "warning", "Snapshots do not work",
            f"{exc} Until they do, the agent and lpkg change nothing.",
            "Snapshots of / do not work. Help me set up /.snapshots.")]
    missing = nested()
    if missing:
        return [finding(
            "snapshots:nested:" + ",".join(missing), "info",
            f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} part of the snapshots of /",
            f"{', '.join(missing)} should be subvolumes of their own (docs/bygglista.md, fas 0). "
            "As plain directories, every snapshot keeps a copy (the journal, lpkg's cache), "
            "so `lpkg clean` frees nothing until the snapshots are gone, and a rollback "
            "takes the logs back too.",
            f"{', '.join(missing)} are not btrfs subvolumes of their own. "
            "How do I turn them into subvolumes safely?")]
    return []


def crashes(run: Run = run, since: str = CRASH_WINDOW) -> list[dict]:
    """Programs that dumped core in the last day, one finding per program."""
    try:
        proc = run(["coredumpctl", "--no-pager", "--json=short", f"--since={since}", "list"])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0 or not proc.stdout.strip():
        return []     # 1: no coredumps
    try:
        dumps = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return []
    count: dict[str, int] = {}
    for d in dumps:
        exe = d.get("exe") or "?"
        count[exe] = count.get(exe, 0) + 1
    return [finding(
        f"crash:{exe}", "warning", f"{os.path.basename(exe)} crashed",
        f"{exe} crashed {n} time(s) in the last day.",
        f"{exe} crashed {n} time(s) in the last day. Look at the coredump "
        "messages in the journal and tell me why.")
        for exe, n in sorted(count.items())]


# systemd's message ids (sd-messages.h): the service manager logs one of
# these for the unit when systemd-oomd or the kernel's OOM killer killed
# processes in it.
OOMD_KILL = "d989611b15e44c9dbf31e3c81256e4ed"
KERNEL_OOM = "fe6faa94e7774663a0da52717891d8ef"
UNIT_NAME_RE = re.compile(r"^(?:app-(?:flatpak-)?)?(?P<name>.+?)(?:@[^.]*|-\d+)?\.(?:service|scope)$")
# What systemd accepts in a unit name (unit_name_is_valid). Anything else in
# UNIT/USER_UNIT is forged text, which must not reach the report.
VALID_UNIT_RE = re.compile(r"^[A-Za-z0-9:_.\\@-]{1,255}$")
# The kernel counts an OOM kill in every ancestor cgroup, so PID 1 also logs
# it for user@UID.service when one app in the session was killed. The user
# manager logs the app itself: the ancestor counts only without that.
ANCESTOR_UNIT_RE = re.compile(r"^(?:user|user-runtime-dir)@(?P<uid>\d+)\.service$")
SYSTEMD_EXES = ("/usr/lib/systemd/systemd", "/lib/systemd/systemd")


def program_name(unit: str) -> str:
    """app-org.mozilla.firefox@1a2b.service -> org.mozilla.firefox;
    app-flatpak-com.valvesoftware.Steam-4242.scope -> com.valvesoftware.Steam;
    ai-llm.service -> ai-llm. A login session scope keeps its name."""
    if re.fullmatch(r"session-\w+\.scope", unit):
        return unit
    m = UNIT_NAME_RE.match(unit)
    return m.group("name") if m else unit


def _oom_unit(e: dict) -> str | None:
    """The unit an OOM message is about, if a service manager wrote it.
    MESSAGE_ID, UNIT and USER_UNIT can be logged by any process; the fields
    starting with _ are added by journald and cannot be forged. PID 1 logs
    UNIT. A user manager logs USER_UNIT from user@UID.service/init.scope,
    running systemd, as that UID."""
    if isinstance(e.get("UNIT"), str):
        unit = e["UNIT"]
        if e.get("_PID") != "1" or e.get("_UID") != "0":
            return None
    elif isinstance(e.get("USER_UNIT"), str):
        unit, uid = e["USER_UNIT"], e.get("_UID")
        if not (isinstance(uid, str) and uid.isdigit()
                and e.get("_EXE") in SYSTEMD_EXES
                and str(e.get("_SYSTEMD_CGROUP", "")).endswith(f"/user@{uid}.service/init.scope")):
            return None
    else:
        return None
    if not VALID_UNIT_RE.match(unit):
        return None
    return unit


def oom_kills(run: Run = run, since: str = CRASH_WINDOW) -> list[dict]:
    """Programs closed because the memory ran out, in the last day: by
    systemd-oomd (desktop-defaults) before the desktop froze, or by the
    kernel. One finding per program."""
    try:
        proc = run(["journalctl", "--no-pager", "-q", "-o", "json", f"--since={since}",
                    f"MESSAGE_ID={OOMD_KILL}", f"MESSAGE_ID={KERNEL_OOM}"])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    kills: dict[str, dict] = {}
    sessions: dict[str, dict] = {}       # user@UID.service, as PID 1 saw it
    reported_by_user = set()             # UIDs whose user manager logged the app
    for line in proc.stdout.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        unit = _oom_unit(e)
        if unit is None:
            continue
        kind = "oomd" if e.get("MESSAGE_ID") == OOMD_KILL else "kernel"
        if "USER_UNIT" in e and "UNIT" not in e:
            reported_by_user.add(e["_UID"])
        m = ANCESTOR_UNIT_RE.match(unit)
        if m:
            sessions.setdefault(m.group("uid"), {"oomd": 0, "kernel": 0})[kind] += 1
            continue
        kills.setdefault(program_name(unit), {"oomd": 0, "kernel": 0})[kind] += 1
    # The kernel counts a kill in an app in every ancestor cgroup, so PID 1
    # also logs it for user@UID.service, and the user manager logs the app.
    # Only when the user manager logged nothing was the session itself hit.
    for uid, k in sessions.items():
        if uid not in reported_by_user:
            kills[f"user@{uid}"] = k
    out = []
    for name, k in sorted(kills.items()):
        what = f"The whole session of user {name[5:]}" if name.startswith("user@") else name
        by = []
        if k["oomd"]:
            by.append(f"systemd-oomd closed it {k['oomd']} time(s) to keep the computer from freezing")
        if k["kernel"]:
            by.append(f"the kernel's OOM killer killed it {k['kernel']} time(s)")
        out.append(finding(
            f"memory:oom:{name}", "warning", f"{what} was closed: the memory ran out",
            "In the last day " + ", and ".join(by) + ".",
            f"{what} was closed because the memory ran out. What used the memory, "
            "and what can I do about it?"))
    return out


def battery(sys_dir: Path = SYS) -> list[dict]:
    out = []
    for ps in sorted((sys_dir / "class/power_supply").glob("*")):
        try:
            if (ps / "type").read_text().strip() != "Battery":
                continue
            full = design = None
            for a, b in (("energy_full", "energy_full_design"),
                         ("charge_full", "charge_full_design")):
                if (ps / a).exists() and (ps / b).exists():
                    full, design = int((ps / a).read_text()), int((ps / b).read_text())
                    break
        except (OSError, ValueError):
            continue
        if full and design and 100 * full / design < BATTERY_INFO:
            health = round(100 * full / design)
            out.append(finding(
                f"battery:{ps.name}:{health // 10}", "info", "The battery has worn",
                f"It holds {health} % of its design capacity.",
                "My battery holds much less than it did. What can I do to make "
                "it last (e.g. a charge limit)?"))
    return out


def _visible(path: Path) -> bool:
    """exists(), but a directory closed to this user (/var/lib/ai is 0700)
    counts as nothing to report instead of a failed check."""
    try:
        return path.exists()
    except PermissionError:
        return False


def new_configs(paths: tuple[Path, ...] = NEW_CONFIGS) -> list[dict]:
    return [finding(
        f"new-config:{p}", "info", f"A new {p.name.removesuffix('.new')} is waiting",
        f"install-agent.sh left the repository's version in {p}.",
        f"Compare {p} with the file in use and tell me what is new.")
        for p in paths if _visible(p)]


def local_model(flag: Path | None = None) -> list[dict]:
    """`ai-local on` lasts until reboot: say so, in case it was forgotten."""
    from . import local
    if not local.active(flag):
        return []
    return [finding(
        "local:on", "info", "The agent uses the local model",
        "Switched with `sudo ai-local on`; `sudo ai-local off` goes back to the provider.",
        "Is the network back, so that I can switch you back from the local model?")]


ADVISORY_RANK = ("Critical", "High", "Medium", "Low")
ADVISORIES_STALE = 3      # days without fetched advisories before saying so


def security(store: Path | None = None, db: Path | None = None,
             now: _dt.datetime | None = None, recipes: Path | None = None) -> list[dict]:
    """LFS/BLFS security advisories for installed packages (fetched daily by
    ai-advisories.timer), one finding per package. A new advisory changes the
    id, so it is notified again."""
    data = advisories.load(store)
    if data is None:
        if not (store or advisories.store_path()).parent.is_dir():
            return []  # ai-advisories is not installed
        return [finding(
            "advisories:never", "info", "No security advisories fetched yet",
            "ai-advisories.timer fetches the LFS/BLFS advisories once a day.",
            "Security advisories have not been fetched. Can you see why "
            "ai-advisories.service fails?")]
    out = []
    age = advisories.age_days(data, now)
    if age is not None and age > ADVISORIES_STALE:
        out.append(finding(
            "advisories:stale", "warning",
            f"Security advisories not updated for {int(age)} days",
            "ai-advisories.service fetches them from linuxfromscratch.org once a day.",
            "The security advisories have not been updated for days. Why does "
            "ai-advisories.service fail?"))
    by_package: dict[str, list[dict]] = {}
    for m in advisories.match(data.get("advisories", []), advisories.installed_packages(db),
                              advisories.recipe_versions(recipes), advisories.acknowledged()):
        by_package.setdefault(m["package"], []).append(m)
    for package, ms in sorted(by_package.items()):
        worst = min(ADVISORY_RANK.index(m["severity"]) for m in ms)
        affected = [m for m in ms if m["status"] == "affected"]
        fixed = sorted({m["fixed_in"] for m in affected if m.get("fixed_in")},
                       key=advisories.version_key)
        ids = ", ".join(f"{m['id']} ({m['severity']})" for m in ms)
        recipe = next((m["recipe"] for m in ms if m.get("recipe")), None)
        installed = ms[0]["installed"]
        if affected:
            severity = "problem" if worst <= 1 else "warning"
            title = (f"{package} {installed}: {len(ms)} security "
                     f"advisor{'y' if len(ms) == 1 else 'ies'}, worst {ADVISORY_RANK[worst]}")
            detail = f"{ids}. Fixed in {package} {fixed[-1]}." if fixed else ids
        else:
            severity = "warning" if worst <= 1 else "info"
            title = f"{package} {installed}: read the security advisory"
            detail = (f"{ids}. The fix is a patch, a setting or a version the advisory does "
                      f"not name for this one. Dealt with it? sudo ai-advisories ack ID")
        if recipe:
            detail += f" Update: sudo lpkg upgrade {package} ({recipe})."
            ask = (f"LFS security advisories {', '.join(m['id'] for m in ms)} concern {package} "
                   f"{installed}, and the recipe has {recipe}. Should I update it now?")
        else:
            ask = (f"LFS security advisories {', '.join(m['id'] for m in ms)} concern {package} "
                   f"{installed}. Am I affected, and how do I update it?")
        out.append(finding(
            f"advisory:{package}:" + ",".join(sorted(m["id"] for m in ms)), severity,
            title, detail, ask))
    return out


def restarts(path: Path | None = None, now: _dt.datetime | None = None) -> list[dict]:
    """Services and sessions that still run files an update replaced
    (ai-restarts.service, run before every check). A report older than
    STALE_HOURS says nothing about now and is left out."""
    data = _restarts.load(path)
    if not data or (age_hours(data, now) or 0) > STALE_HOURS:
        return []
    units = data.get("units", [])
    out = []
    services = [e for e in units if e.get("action") in ("restart", "sudo")]
    if services:
        names = sorted(e["unit"] for e in services)
        mine = [e["unit"] for e in services if e["action"] == "restart"]
        theirs = [e["unit"] for e in services if e["action"] == "sudo"]
        detail = "; ".join(f"{e['unit']} uses {', '.join(e['files'][:2])}" for e in services)
        if theirs:
            detail += f". Only you may restart {', '.join(theirs)}: sudo systemctl restart UNIT."
        out.append(finding(
            "restart:" + ",".join(names), "warning",
            f"{len(names)} service{'s' if len(names) > 1 else ''} still run{'' if len(names) > 1 else 's'} "
            "replaced files",
            detail,
            f"After an update {', '.join(names)} still run the old files. "
            + (f"Should I restart {', '.join(mine)}?" if mine else "How do I restart them?")))
    other = [e for e in units if e.get("action") not in ("restart", "sudo")]
    if other:
        actions = {e["action"] for e in other}
        severity = "warning" if actions & {"reboot", "reexec"} else "info"
        how, title = (("restart the computer", "Restart the computer to finish the update")
                      if "reboot" in actions else
                      ("sudo systemctl daemon-reexec", "systemd runs replaced files")
                      if "reexec" in actions else
                      ("log out and in again", "Log out and in to finish the update"))
        programs = sorted({p for e in other for p in e.get("programs", [])})
        out.append(finding(
            "restart-session:" + ",".join(sorted(e["unit"] for e in other)), severity, title,
            f"{', '.join(programs)} still run files an update replaced: {how}.",
            "Which programs still run replaced files after the update, and what is "
            "the least disruptive way to restart them?"))
    return out


BACKUP_WARN_DAYS = 7      # a backup older than this is a warning, again every week
HOME_SNAPSHOT_STALE = 3   # hours without a home snapshot (the timer is hourly)


def backups(state: Path | None = None, now: _dt.datetime | None = None) -> list[dict]:
    """The hourly home snapshots and the backup to the external disk
    (ai-backup), from /var/lib/ai-backup/state.json."""
    path = state or backup.state_path()
    if not path.parent.is_dir():
        return []  # ai-backup is not installed
    st = backup.load_state(path)
    out = []
    h = st.get("home_snapshot")
    age = backup.age_days(h["time"], now) if h else None
    if age is not None and age * 24 > HOME_SNAPSHOT_STALE:
        out.append(finding(
            "home-snapshots:stale", "warning",
            f"No snapshot of /home for {int(age * 24)} hours",
            "ai-home-snapshot.timer takes one every hour: see journalctl -u ai-home-snapshot.",
            "The hourly snapshots of /home have stopped. Why does ai-home-snapshot.service fail?"))
    b = st.get("last_backup")
    if not b:
        out.append(finding(
            "backup:never", "info", "No backup on an external disk yet",
            f"Format a disk as btrfs with the label {backup.LABEL} (LUKS-encrypted is best), "
            "plug it in and run sudo ai-backup enroll: then the backup starts by itself "
            "whenever it is plugged in. See docs/agent.md#säkerhetskopior.",
            "How do I set up the backup to an external disk?"))
        return out
    age = backup.age_days(b.get("time"), now)
    if age is not None and age > BACKUP_WARN_DAYS:
        out.append(finding(
            f"backup:old:{int(age // BACKUP_WARN_DAYS)}", "warning",
            f"The last backup is {int(age)} days old",
            f"Plug in the disk labelled {b.get('label', backup.LABEL)}: the backup starts by itself.",
            "When was my last backup, and what does it contain?"))
    if not b.get("encrypted"):
        out.append(finding(
            "backup:unencrypted", "info", "The backup disk is not encrypted",
            "It holds a copy of / and /home, /etc/shadow and your files included. Anyone with "
            "the disk can read them. Use a LUKS-encrypted disk, see docs/agent.md#säkerhetskopior.",
            "How do I move my backups to an encrypted disk?"))
    return out


def firewall(run: Run = run, installed: Callable[[], bool] = _firewall.installed) -> list[dict]:
    """nftables installed but not running. A broken rule file makes the unit
    fail (with the closed fallback loaded): failed_units reports that."""
    if not installed():
        return []
    state = run(["systemctl", "is-active", "nftables.service"]).stdout.strip()
    if state not in ("inactive", "unknown"):
        return []
    return [finding(
        "firewall:off", "warning", "The firewall is off",
        "nftables.service is not running, so every listening port can be reached from the "
        "network. Turn it on: sudo systemctl enable --now nftables",
        "Why is the firewall off, and which ports are reachable from the network now?")]


UPSTREAM_STALE = 14       # days: an older check of upstream versions is not shown


def upstream(path: Path | None = None, now: _dt.datetime | None = None) -> list[dict]:
    """Recipes with a newer upstream release (ai-upstream.timer, weekly). Only
    info: the recipe has to be updated before there is anything to install."""
    from .mcp_packages import load_upstream
    data = load_upstream(path)
    if not data:
        return []
    age = backup.age_days(data.get("checked"), now)
    if age is None or age > UPSTREAM_STALE:
        return []
    newer = [r for r in data.get("recipes", []) if r.get("status") == "newer"]
    if not newer:
        return []
    names = ", ".join(f"{r['name']} {r['version']} → {r['newest']}" for r in newer)
    return [finding(
        "upstream:" + ",".join(sorted(f"{r['name']}-{r['newest']}" for r in newer)), "info",
        f"{len(newer)} recipe{'s' if len(newer) > 1 else ''} behind upstream",
        f"{names}. Update the recipes (git pull in /usr/src/ai-native-lfs, or edit them), "
        "then sudo lpkg upgrade.",
        "Which recipes are behind upstream, and are any of the new versions important?")]


PRINT_JOB_STUCK = 1       # hours a job may wait on a printer that is not stopped


def printers(status: Callable[[], dict] = _printers.status,
             now: _dt.datetime | None = None) -> list[dict]:
    """A stopped printer (CUPS stops a queue when the printer fails), and jobs
    that have waited a long time on one that is not stopped. A printer that
    is stopped with nothing waiting is only info: the next job would wait."""
    state = status()
    if not state.get("running"):
        return []
    out = []
    for p in state["printers"]:
        name, jobs = p["name"], p["jobs"]
        why = p["message"] or ", ".join(p["reasons"]) or "no reason given"
        if p["state"] == "stopped":
            waiting = f"{jobs} job{'s' if jobs != 1 else ''} waiting. " if jobs else ""
            out.append(finding(
                f"printer:stopped:{name}", "warning" if jobs else "info",
                f"The printer {name} is stopped",
                f"CUPS has stopped the queue ({why}). {waiting}Check the printer, then start "
                f"the queue again: cupsenable {name} (as a member of lpadmin, or with sudo)",
                f"Why did the printer {name} stop, and how do I get it printing again?"))
            continue
        old = [j for j in state["jobs"] if j["printer"] == name
               and (_printers.age_hours(j["submitted"], now) or 0) > PRINT_JOB_STUCK]
        if old:
            out.append(finding(
                f"printer:stuck:{name}", "warning", f"Print jobs are stuck on {name}",
                f"{len(old)} job{'s have' if len(old) != 1 else ' has'} waited more than "
                f"{PRINT_JOB_STUCK} hour ({why}). Is the printer on and connected? "
                f"Cancel them with: cancel -a {name}",
                f"Why are my print jobs stuck on {name}?"))
    return out


def flatpak(status: Callable[[], dict] = _flatpaks.status) -> list[dict]:
    """Flatpak programs installed while the NVIDIA userspace for Flatpak does
    not match the loaded driver: they cannot use the NVIDIA card (games in
    Steam fall back to the AMD graphics or do not start)."""
    st = status()
    gl = st.get("nvidia_gl")
    if not st.get("apps") or not gl or gl["installed"]:
        return []
    return [finding(
        f"flatpak:nvidia-gl:{st['nvidia_driver']}", "warning",
        "Flatpak programs cannot use the NVIDIA card",
        f"The NVIDIA driver is {st['nvidia_driver']}, but {gl['extension']} is not installed "
        "(it has to match the driver exactly). Run: flatpak update",
        "Why can't my Flatpak programs use the NVIDIA card?")]


FLATPAK_UPDATES_STALE = 3   # days: an older check of Flatpak updates is not shown


def flatpak_updates(path: Path | None = None, now: _dt.datetime | None = None) -> list[dict]:
    """Flatpak updates waiting (ai-flatpak-updates.timer, daily). Only info:
    flatpak update installs them, and the app store (ai-store) as well."""
    data = _flatpaks.load_updates(path)
    if not data or not data.get("updates"):
        return []
    age = backup.age_days(data.get("checked"), now)
    if age is None or age > FLATPAK_UPDATES_STALE:
        return []
    ups = data["updates"]
    apps = sorted(u["id"] for u in ups if u["kind"] == "app")
    what = (", ".join(apps) if apps else "") + \
        (f"{' and ' if apps else ''}{len(ups) - len(apps)} runtime"
         f"{'s' if len(ups) - len(apps) != 1 else ''}" if len(ups) > len(apps) else "")
    return [finding(
        "flatpak-updates:" + ",".join(sorted(u["ref"] for u in ups)), "info",
        f"{len(ups)} Flatpak update{'s' if len(ups) != 1 else ''}",
        f"{what}. Install them with: flatpak update (or in the app store)",
        "Which Flatpak updates are waiting, and is any of them important?")]


DISK_HEALTH_STALE = 3   # days: an older SMART report is not shown
DISK_WORN = 90          # NVMe percentage_used: the rated endurance nearly spent


NVME_FAILING_BITS = _disks.NVME_FAILING_BITS


def disk_health(path: Path | None = None, now: _dt.datetime | None = None) -> list[dict]:
    """SMART from ai-disk-health.timer (daily, root). A disk that says it is
    failing is a problem: back up now. Worn, or with media errors or bad
    sectors, is a warning."""
    data = _disks.load(path)
    if not data:
        return []
    age = backup.age_days(data.get("checked"), now)
    if age is None or age > DISK_HEALTH_STALE:
        return []
    out = []
    backup_now = "Back up now (sudo ai-backup run, or copy what matters), then replace the disk."
    for d in data.get("disks", []):
        if not isinstance(d, dict) or not isinstance(d.get("device"), str):
            continue
        dev, model = d["device"], d.get("model") or "the disk"
        why = list(d.get("smartctl_flags") or [])
        cw = d.get("critical_warning") or 0
        if cw:
            why.append(f"NVMe critical warning 0x{cw:02x}")
        if d.get("failing_attributes"):
            why.append("failing: " + ", ".join(d["failing_attributes"]))
        # smartctl reports an NVMe disk as failed for any critical warning,
        # also when it only was too hot (bit 1) at the moment of the check.
        temperature_only = bool(cw) and not cw & NVME_FAILING_BITS
        failing = (d.get("passed") is False and not temperature_only) \
            or bool(cw & NVME_FAILING_BITS) \
            or any(a.endswith("(now)") for a in d.get("failing_attributes") or [])
        if temperature_only and not failing:
            out.append(finding(
                f"disk:temperature:{dev}", "warning", f"{dev} was too hot or too cold",
                f"{model} reported a temperature outside its limits at the last check "
                f"(NVMe critical warning 0x{cw:02x}). It slows down to protect itself. "
                "Keep the air vents free and check again when the computer is idle.",
                f"{dev} reported a temperature warning. Is it overheating?"))
        if failing:
            out.append(finding(
                f"disk:failing:{dev}", "problem", f"{dev} reports that it is failing",
                f"{model}: " + "; ".join(why or ["SMART status FAILED"]) + ". " + backup_now,
                f"SMART says {dev} is failing. What should I do?"))
            continue
        used = d.get("percentage_used")
        if used is not None and used >= DISK_WORN:
            out.append(finding(
                f"disk:worn:{dev}:{used // 10}", "warning", f"{dev} is nearly worn out",
                f"{model} has used {used} % of its rated endurance"
                + (f" ({d['written_tb']} TB written)" if d.get("written_tb") is not None else "")
                + ". Plan to replace it, and keep the backups current.",
                f"How long will {dev} last, and what should I replace it with?"))
        errors = d.get("media_errors") or 0
        bad = {k: v for k, v in (d.get("bad_sectors") or {}).items() if v}
        if errors or bad:
            what = ", ".join(([f"{errors} media errors"] if errors else [])
                             + [f"{v} {k} sectors" for k, v in bad.items()])
            out.append(finding(
                f"disk:errors:{dev}:{errors + sum(bad.values())}", "warning",
                f"{dev} has had read errors",
                f"{model}: {what}. The disk still works, but keep the backups current "
                "and watch whether the number grows.",
                f"{dev} reports {what}. Is it dying?"))
    return out


FIRMWARE_STALE = 21       # days without a firmware check before saying so (weekly timer)


def firmware(store: Path | None = None, now: _dt.datetime | None = None,
             dmi: Path | None = None) -> list[dict]:
    """A newer BIOS from the maker (ai-firmware.timer, weekly). The id holds
    the new version, so each release is notified once. A security fix makes
    it a warning; otherwise it is info."""
    data = _firmware.load(store)
    if data is None:
        if not (store or _firmware.store_path()).parent.is_dir():
            return []  # ai-firmware is not installed
        return [finding(
            "firmware:never", "info", "BIOS updates have not been looked for yet",
            "ai-firmware.timer looks in Lenovo's catalog once a week.",
            "BIOS updates have not been checked. Can you see why ai-firmware.service fails?")]
    if not data.get("supported"):
        return []
    out = []
    age = _firmware.age_days(data, now)
    if age is not None and age > FIRMWARE_STALE:
        out.append(finding(
            "firmware:stale", "info", f"BIOS updates not checked for {int(age)} days",
            "ai-firmware.service looks in Lenovo's catalog once a week.",
            "Why does ai-firmware.service fail?"))
    st = _firmware.status(data, dmi or _firmware.DMI)
    if st["update"]:
        cves = st["cves"]
        severity = "warning" if cves or st["severity"] == "critical" else "info"
        detail = (f"Lenovo released BIOS {st['latest']} on {st['date']} "
                  f"({st['severity'] or 'no severity given'}); this laptop has {st['installed']}."
                  + (f" Fixes {', '.join(cves)}." if cves else "")
                  + " Lenovo ships it as a Windows program: see docs/vardag.md#firmware.")
        out.append(finding(
            f"firmware:bios:{st['latest']}", severity,
            f"BIOS update {st['latest']} available" + (" (security fix)" if cves else ""),
            detail,
            f"Lenovo has released BIOS {st['latest']} (I have {st['installed']}). What does it "
            "change, is it worth installing, and how do I install it without Windows?"))
    return out


CHECKS: dict[str, Callable[[], list[dict]]] = {
    "failed_units": failed_units, "disk_space": disk_space, "kernel": kernel,
    "packages": packages, "snapshots": snapshots, "crashes": crashes,
    "battery": battery, "new_configs": new_configs, "local_model": local_model,
    "security": security, "restarts": restarts, "backups": backups,
    "firewall": firewall, "upstream": upstream, "printers": printers,
    "flatpak": flatpak, "flatpak_updates": flatpak_updates, "disk_health": disk_health,
    "oom_kills": oom_kills, "btrfs": btrfs, "firmware": firmware,
}


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).astimezone()


def run_checks(checks: dict[str, Callable[[], list[dict]]] | None = None) -> dict:
    findings, errors = [], []
    for name, check in (checks or CHECKS).items():
        try:
            findings.extend(check())
        except Exception as exc:  # one broken check must not hide the others
            errors.append({"check": name, "error": redact(f"{type(exc).__name__}: {exc}")})
    findings.sort(key=lambda f: (SEVERITIES.index(f["severity"]), f["id"]))
    return {"checked": _now().isoformat(timespec="seconds"),
            "findings": findings, "errors": errors}


def save(report: dict, path: Path | None = None) -> None:
    """Atomically, readable by everyone (the desktop user's notifier and the
    applet read it). Findings carry no secrets: everything passed redact()."""
    path = path or REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".report.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load(path: Path | None = None) -> dict | None:
    try:
        report = json.loads((path or REPORT).read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return report if isinstance(report, dict) and isinstance(report.get("findings"), list) else None


def age_hours(report: dict, now: _dt.datetime | None = None) -> float | None:
    try:
        checked = _dt.datetime.fromisoformat(report["checked"])
    except (KeyError, TypeError, ValueError):
        return None
    return ((now or _now()) - checked).total_seconds() / 3600


# --- notifications -------------------------------------------------------------

STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "ai-health"
SERVER_WAIT = 120         # seconds to wait for the notification server at login
ANSWER_WAIT = 3600        # an unanswered notification is given up after this


def server_ready(wait: int = SERVER_WAIT, run: Run = run_in_session,
                 sleep: Callable[[float], None] | None = None) -> bool:
    """Whether a notification server is on the session bus, waiting for one
    to start (the notifier can start before COSMIC's). Without one,
    notify-send --wait would wait for ever."""
    argv = ["busctl", "--user", "--no-pager", "call", "org.freedesktop.DBus",
            "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", "s",
            "org.freedesktop.Notifications"]
    for i in range(max(wait // 5, 0) + 1):
        try:
            if run(argv).stdout.strip() == "b true":
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False
        if i < wait // 5:
            (sleep or time.sleep)(5)
    return False


def new_findings(report: dict, state: Path) -> list[dict]:
    """The notifiable findings not notified before. Remembers exactly the
    current ones, so a problem that goes away and comes back is new again."""
    current = [f for f in report["findings"] if f.get("severity") in NOTIFIED]
    seen_file = state / "notified.json"
    try:
        seen = set(json.loads(seen_file.read_text()))
    except (OSError, json.JSONDecodeError, TypeError):
        seen = set()
    state.mkdir(parents=True, exist_ok=True)
    tmp = seen_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(f["id"] for f in current)))
    os.replace(tmp, seen_file)
    return [f for f in current if f["id"] not in seen]


def message(findings: list[dict]) -> tuple[str, str, str, str]:
    """(icon, title, body, question for the agent) for one notification."""
    icon = "dialog-error" if any(f["severity"] == "problem" for f in findings) else "dialog-warning"
    if len(findings) == 1:
        f = findings[0]
        return icon, f["title"], f["detail"], f["ask"]
    titles = [f["title"] for f in findings]
    return (icon, f"The health check found {len(findings)} things",
            "\n".join(f"• {t}" for t in titles),
            "The health check found: " + "; ".join(titles) +
            ". Look into them, the most important first.")


def may_notify(groups: Callable[[], list[int]] = os.getgroups) -> bool:
    """Only for members of ai-users (who can talk to the agent)."""
    try:
        gid = grp.getgrnam("ai-users").gr_gid
    except KeyError:
        return False
    return os.geteuid() == 0 or gid in groups() or gid == os.getegid()


def _wayland_env() -> dict:
    """A user service may lack WAYLAND_DISPLAY, which the terminal needs."""
    env = dict(os.environ)
    runtime = env.get("XDG_RUNTIME_DIR")
    if not env.get("WAYLAND_DISPLAY") and runtime and Path(runtime, "wayland-0").exists():
        env["WAYLAND_DISPLAY"] = "wayland-0"
    return env


def notify(report: dict | None, state: Path = STATE,
           send: Callable[[list[str]], str] | None = None,
           spawn: Callable[[list[str]], None] | None = None,
           ready: Callable[[], bool] = server_ready) -> str:
    """Show one notification for the new findings; start `ai` about them in
    a terminal if asked. Returns what happened (for the journal)."""
    if report is None:
        return "no report"
    hours = age_hours(report)
    if hours is None or hours > STALE_HOURS:
        return "report is stale"
    if not ready():
        return "no notification server"
    fresh = new_findings(report, state)
    if not fresh:
        return "nothing new"
    exe = shutil.which("notify-send")
    if send is None and exe is None:
        return "notify-send is not installed"
    icon, title, body, ask = message(fresh)
    argv = [exe or "notify-send", "--app-name=AI agent", f"--icon={icon}", "--wait",
            "--action=ask=Ask the agent", "--action=dismiss=Dismiss", title, body]

    def _send(argv: list[str]) -> str:
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, check=False,
                                  timeout=ANSWER_WAIT)
        except subprocess.TimeoutExpired:
            return ""
        return proc.stdout.strip().split()[-1] if proc.stdout.strip() else ""

    def _spawn(argv: list[str]) -> None:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True,
                         cwd=Path.home(), env=_wayland_env())

    answer = (send or _send)(argv)
    if answer != "ask":
        return f"notified {len(fresh)}"
    term = terminal_command()        # the same terminal as the launcher's
    if term is None:
        return f"notified {len(fresh)}; no terminal for the question"
    (spawn or _spawn)([*term, "ai", "-i", "--", ask])
    return f"notified {len(fresh)}; asked the agent"


# --- command line ---------------------------------------------------------------

MARK = {"problem": "✗", "warning": "!", "info": "·"}


def show(report: dict | None, out=None) -> int:
    out = out or sys.stdout
    if report is None:
        print(f"no report in {REPORT}: is ai-health.timer running? "
              "(or run: ai-health check)", file=out)
        return 1
    hours = age_hours(report)
    stale = " (old: is ai-health.timer running?)" if hours is None or hours > STALE_HOURS else ""
    print(f"checked {report.get('checked', '?')}{stale}", file=out)
    if not report["findings"]:
        print("nothing to look at", file=out)
    for f in report["findings"]:
        print(f"{MARK.get(f.get('severity'), '?')} {f.get('title')}", file=out)
        if f.get("detail"):
            print(f"    {f['detail']}", file=out)
        if f.get("ask"):
            print(f"    ask: ai {shlex.quote(f['ask'])}", file=out)
    for e in report.get("errors", []):
        print(f"? the check {e.get('check')} failed: {e.get('error')}", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-health", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("show", help="show the last report (the default)")
    s.add_argument("--json", action="store_true")
    c = sub.add_parser("check", help="run the checks now")
    c.add_argument("--save", action="store_true", help=f"save the report to {REPORT}")
    c.add_argument("--json", action="store_true")
    sub.add_parser("notify", help="notify about new findings (desktop session)")
    args = p.parse_args(argv)

    if args.cmd == "check":
        report = run_checks()
        if args.save:
            save(report)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=1))
        elif not args.save:
            show(report)
        else:
            print(f"ai-health: {len(report['findings'])} finding(s), "
                  f"{len(report['errors'])} failed check(s)")
        return 0
    if args.cmd == "notify":
        if not may_notify():
            print("ai-health: not in the group ai-users; nothing to do")
            return 0
        print(f"ai-health: {notify(load())}")
        return 0
    report = load()
    if getattr(args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0 if report else 1
    return show(report)


if __name__ == "__main__":
    sys.exit(main())
