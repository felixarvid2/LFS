"""Disk health from SMART: warn before the SSD fails, while there is still
time to back up.

ai-disk-health.service (root, daily, ai-disk-health.timer) runs
`smartctl -j -i -H -A` (smartmontools) on each internal disk and saves a
summary to /var/cache/ai-disk-health/report.json, readable by everyone: the
health check and the agent's hardware server read it. Reading SMART needs
root (an NVMe admin command or SG_IO), which the agent does not have.

Serial numbers and WWNs are never saved: only the model, the device name and
the health values.

    ai-disk-health              check now and print the summary (root)
    ai-disk-health --save       ... and save it (the service)
    ai-disk-health --json       print it as JSON
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable

SYS = Path(os.environ.get("AI_SYS", "/sys"))
REPORT = Path(os.environ.get("AI_DISK_HEALTH", "/var/cache/ai-disk-health/report.json"))
TIMEOUT = 60

# smartctl's exit status is a bit mask (smartctl(8), RETURN VALUES).
EXIT_BITS = {
    0: "command line did not parse",
    1: "device open failed",
    2: "a SMART command failed",
    3: "SMART status: the disk is failing",
    4: "attributes at or below their threshold now",
    5: "attributes were at or below their threshold in the past",
    6: "the device error log has errors",
    7: "the self-test log has errors",
}
# NVMe critical warning bits that mean the disk is failing: spare below the
# threshold (0), reliability degraded (2), read-only (3), volatile memory
# backup failed (4), persistent memory region read-only (5). Bit 1 is the
# temperature, which smartctl also reports as "FAILED".
NVME_FAILING_BITS = 0x3D
NVME_TEMPERATURE_BIT = 0x02
# ATA attributes that count sectors the disk has given up on or is about to.
ATA_BAD_SECTORS = {5: "reallocated", 197: "pending", 198: "uncorrectable"}

Runner = Callable[[list[str]], subprocess.CompletedProcess]


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT,
                          env={"LANG": "C", "PATH": "/usr/bin:/usr/sbin:/bin:/sbin"})


def smartctl() -> str | None:
    return shutil.which("smartctl", path="/usr/sbin:/usr/bin:/sbin:/bin")


def devices(sys_dir: Path | None = None) -> list[str]:
    """Internal disks: NVMe controllers, and SATA disks that are neither
    removable nor on USB (a USB bridge needs its own -d option, and the
    backup disk is plugged in only now and then)."""
    sys_dir = sys_dir or SYS
    out = [f"/dev/{c.name}" for c in sorted((sys_dir / "class/nvme").glob("nvme*"))
           if c.name[4:].isdigit()]
    for b in sorted((sys_dir / "block").glob("sd*")):
        try:
            removable = (b / "removable").read_text().strip() == "1"
            path = os.path.realpath(b)
        except OSError:
            continue
        if not removable and "/usb" not in path:
            out.append(f"/dev/{b.name}")
    return out


def _num(value) -> int | None:
    """smartctl writes numbers too large for JSON as strings beside them; the
    values used here are small, and anything else counts as unknown."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def failed_bits(status: int) -> list[str]:
    # Bits 0-1 mean smartctl could not open the disk (reported as an error);
    # the others say something about the disk or what could be read.
    return [EXIT_BITS[b] for b in range(2, 8) if status & (1 << b)]


def summarize(device: str, data: dict) -> dict:
    """The health values of one disk from smartctl's JSON. No serial
    number, no WWN."""
    status = _num(data.get("smartctl", {}).get("exit_status")) or 0
    passed = data.get("smart_status", {}).get("passed")
    out = {
        "device": device,
        "model": data.get("model_name") or data.get("model_family"),
        "protocol": data.get("device", {}).get("protocol"),
        "passed": passed if isinstance(passed, bool) else None,
        "temperature": _num(data.get("temperature", {}).get("current")),
        "power_on_hours": _num(data.get("power_on_time", {}).get("hours")),
        "smartctl_flags": failed_bits(status),
    }
    nvme = data.get("nvme_smart_health_information_log")
    if isinstance(nvme, dict):
        units = _num(nvme.get("data_units_written"))
        out.update({
            "critical_warning": _num(nvme.get("critical_warning")),
            "percentage_used": _num(nvme.get("percentage_used")),
            "available_spare": _num(nvme.get("available_spare")),
            "available_spare_threshold": _num(nvme.get("available_spare_threshold")),
            "media_errors": _num(nvme.get("media_errors")),
            "unsafe_shutdowns": _num(nvme.get("unsafe_shutdowns")),
            # A data unit is 1000 blocks of 512 bytes (NVMe spec).
            "written_tb": round(units * 512_000 / 1e12, 1) if units is not None else None,
        })
        cw = out["critical_warning"] or 0
        out["temperature_warning"] = bool(cw & NVME_TEMPERATURE_BIT)
        if cw and not cw & NVME_FAILING_BITS:
            # Only too hot (or cold): smartctl says FAILED, but the disk is not.
            out["passed"] = True
            out["smartctl_flags"] = [f for f in out["smartctl_flags"] if f != EXIT_BITS[3]]
    table = data.get("ata_smart_attributes", {}).get("table")
    if isinstance(table, list):
        bad, failing = {}, []
        for attr in table:
            if not isinstance(attr, dict):
                continue
            name = ATA_BAD_SECTORS.get(attr.get("id"))
            raw = _num(attr.get("raw", {}).get("value"))
            if name and raw is not None:
                bad[name] = raw
            if attr.get("when_failed") in ("now", "past"):
                failing.append(f"{attr.get('name')} ({attr['when_failed']})")
        out.update({"bad_sectors": bad, "failing_attributes": failing})
    return out


def _error(device: str, data: dict | None, proc: subprocess.CompletedProcess) -> str:
    msgs = []
    if data:
        msgs = [m["string"] for m in data.get("smartctl", {}).get("messages", [])
                if isinstance(m, dict) and m.get("severity") == "error" and m.get("string")]
    if not msgs:
        msgs = (proc.stderr or "").strip().splitlines()[-1:] or [f"smartctl exited with {proc.returncode}"]
    return f"{device}: {'; '.join(msgs)[:200]}"


def check(run: Runner | None = None, sys_dir: Path | None = None,
          tool: str | None = None) -> dict:
    run = run or _run
    tool = smartctl() if tool is None else tool
    report: dict = {"checked": _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds"),
                    "disks": [], "errors": []}
    if not tool:
        report["errors"].append("smartctl is not installed (smartmontools)")
        return report
    for dev in devices(sys_dir):
        try:
            proc = run([tool, "-j", "-i", "-H", "-A", dev])
        except (OSError, subprocess.TimeoutExpired) as exc:
            report["errors"].append(f"{dev}: {type(exc).__name__}")
            continue
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            data = None
        # Bits 0-1: smartctl could not open the disk. Bit 2 (a SMART
        # command failed) only counts when no health status came back.
        if not isinstance(data, dict) or proc.returncode & 0b11 or \
                (proc.returncode & 0b100 and "smart_status" not in data):
            report["errors"].append(_error(dev, data if isinstance(data, dict) else None, proc))
            continue
        report["disks"].append(summarize(dev, data))
    return report


def save(report: dict, path: Path | None = None) -> None:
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
        data = json.loads((path or REPORT).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def describe(d: dict) -> str:
    parts = [f"{d['device']} {d.get('model') or ''}".strip() + ":",
             "OK" if d.get("passed") else "FAILING" if d.get("passed") is False else "unknown"]
    for key, label in (("percentage_used", "used {} %"), ("media_errors", "media errors {}"),
                       ("written_tb", "written {} TB"), ("temperature", "{} °C"),
                       ("power_on_hours", "{} h")):
        if d.get(key) is not None:
            parts.append(label.format(d[key]))
    if d.get("bad_sectors"):
        parts.append(", ".join(f"{k} {v}" for k, v in d["bad_sectors"].items()))
    if d.get("temperature_warning"):
        parts.append("temperature outside its limits")
    parts.extend(d.get("smartctl_flags", []))
    return " ".join(parts[:2]) + (", " + ", ".join(parts[2:]) if parts[2:] else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ai-disk-health", description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", action="store_true", help="print the summary as JSON")
    ap.add_argument("--save", action="store_true", help=f"save it to {REPORT}")
    args = ap.parse_args(argv)
    report = check()
    if args.save:
        save(report)
    if args.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
    else:
        for d in report["disks"]:
            print(describe(d))
        for e in report["errors"]:
            print(f"error: {e}", file=sys.stderr)
    return 1 if report["errors"] and not report["disks"] else 0


if __name__ == "__main__":
    sys.exit(main())
