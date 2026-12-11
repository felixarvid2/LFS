"""How the battery is charged: a charge limit makes it last longer on a laptop
that is mostly plugged in.

Laptops offer this in one of three ways, all under /sys:

    charge_types                  Lenovo (ideapad_laptop, Linux 6.17 and later)
                                  and others: "Fast [Standard] Long_Life".
                                  Long_Life is Lenovo's conservation mode:
                                  charging stops at about 80 %.
    conservation_mode             the same on older kernels, on the ideapad
                                  platform device (1 = on)
    charge_control_end_threshold  ThinkPads, ASUS, Framework and others: the
                                  percentage charging stops at

The setting is kept in /etc/battery-charge.conf, which the agent may change
(it is in the polkit rule's AI_WRITABLE_FILES), so the change is recorded and
can be undone:

    mode = long-life        # standard, long-life or fast
    limit = 80              # where the laptop has charge_control_end_threshold

battery-charge.service applies it at boot and when the battery appears; the
agent restarts it after changing the file. Lenovo's firmware also remembers
conservation mode itself, across reboots.

    ai-battery-charge             what the battery supports and its setting
    ai-battery-charge apply       apply /etc/battery-charge.conf (root)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SYS = Path(os.environ.get("AI_SYS", "/sys"))
CONFIG = Path(os.environ.get("AI_BATTERY_CONF", "/etc/battery-charge.conf"))

# The config's names and the kernel's (charge_types writes "Long_Life"; the
# kernel accepts "Long Life" as well).
MODES = {"standard": "Standard", "long-life": "Long_Life", "fast": "Fast"}
KERNEL_MODES = {v: k for k, v in MODES.items()}
LIMIT_MIN, LIMIT_MAX = 50, 100
# Charging starts again this far below the limit, where the laptop has a
# start threshold (ThinkPads): it would otherwise top up after every small dip.
LIMIT_START_GAP = 5
LINE_RE = re.compile(r"^\s*([a-z_]+)\s*=\s*([A-Za-z0-9_-]+)\s*$")


class ConfigError(Exception):
    pass


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def _int(path: Path) -> int | None:
    value = _read(path)
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def parse_charge_types(text: str | None) -> tuple[str | None, list[str]]:
    """"Fast [Standard] Long_Life" -> ("standard", ["fast", "standard",
    "long-life"]). Types this module does not set (Trickle, Adaptive...) are
    listed under their kernel name in lower case."""
    if not text:
        return None, []
    active, choices = None, []
    for word in text.split():
        selected = word.startswith("[") and word.endswith("]")
        word = word.strip("[]")
        name = KERNEL_MODES.get(word, word.lower())
        choices.append(name)
        if selected:
            active = name
    return active, choices


def conservation_files(sys_dir: Path | None = None) -> list[Path]:
    """ideapad_laptop's conservation_mode (deprecated since Linux 6.17, still
    there)."""
    sys_dir = sys_dir or SYS
    return sorted((sys_dir / "bus/platform/drivers/ideapad_acpi").glob("*/conservation_mode"))


def batteries(sys_dir: Path | None = None) -> list[dict]:
    """Each battery and the charge controls it has; None where it has none."""
    sys_dir = sys_dir or SYS
    legacy = conservation_files(sys_dir)
    out = []
    for ps in sorted((sys_dir / "class/power_supply").glob("*")):
        if _read(ps / "type") != "Battery":
            continue
        active, choices = parse_charge_types(_read(ps / "charge_types"))
        conservation = None
        if not choices and legacy:
            value = _read(legacy[0])
            conservation = value == "1" if value in ("0", "1") else None
            if conservation is not None:
                active, choices = ("long-life" if conservation else "standard"), ["standard", "long-life"]
        out.append({
            "name": ps.name,
            "mode": active,
            "modes": choices or None,
            "mode_via": "charge_types" if (ps / "charge_types").exists() else
                        "conservation_mode" if conservation is not None else None,
            "limit_percent": _int(ps / "charge_control_end_threshold"),
            "start_percent": _int(ps / "charge_control_start_threshold"),
        })
    return out


def parse_config(text: str) -> dict:
    """The few lines of /etc/battery-charge.conf. An unknown key or value is
    an error: a typo must not pass as "no limit"."""
    config: dict = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0]
        if not line.strip():
            continue
        m = LINE_RE.match(line)
        if not m:
            raise ConfigError(f"line {n}: expected key = value")
        key, value = m.groups()
        if key == "mode":
            if value not in MODES:
                raise ConfigError(f"line {n}: mode must be one of {', '.join(MODES)}")
            config["mode"] = value
        elif key == "limit":
            if not value.isdigit() or not LIMIT_MIN <= int(value) <= LIMIT_MAX:
                raise ConfigError(f"line {n}: limit must be a percentage, {LIMIT_MIN}-{LIMIT_MAX}")
            config["limit"] = int(value)
        else:
            raise ConfigError(f"line {n}: unknown setting {key!r} (mode, limit)")
    return config


def load_config(path: Path | None = None) -> dict | None:
    path = path or CONFIG
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        raise ConfigError("the file is not UTF-8 text") from None
    return parse_config(text)


def _write(path: Path, value: str) -> None:
    with open(path, "w") as f:
        f.write(value)


def apply(config: dict, sys_dir: Path | None = None) -> list[str]:
    """Write the setting to every battery that supports it. Returns what was
    done; raises ConfigError if nothing could take a setting that was asked
    for, so the service fails and the health check shows it."""
    sys_dir = sys_dir or SYS
    done, missing = [], []
    bats = [ps for ps in sorted((sys_dir / "class/power_supply").glob("*"))
            if _read(ps / "type") == "Battery"]
    mode = config.get("mode")
    if mode:
        applied = False
        for ps in bats:
            _, choices = parse_charge_types(_read(ps / "charge_types"))
            if mode in choices:
                _write(ps / "charge_types", MODES[mode])
                done.append(f"{ps.name}: charge type {MODES[mode]}")
                applied = True
        if not applied and mode in ("standard", "long-life"):
            for f in conservation_files(sys_dir):
                _write(f, "1" if mode == "long-life" else "0")
                done.append(f"conservation mode {'on' if mode == 'long-life' else 'off'}")
                applied = True
        if not applied:
            missing.append(f"mode = {mode}")
    limit = config.get("limit")
    if limit is not None:
        applied = False
        for ps in bats:
            end = ps / "charge_control_end_threshold"
            if not end.exists():
                continue
            start = ps / "charge_control_start_threshold"
            current_start = _int(start)
            # The start threshold must stay below the end threshold: lower it
            # first when the new limit would pass it.
            if current_start is not None and current_start >= limit:
                _write(start, str(max(limit - LIMIT_START_GAP, 0)))
            _write(end, str(limit))
            done.append(f"{ps.name}: charging stops at {limit} %")
            applied = True
        if not applied:
            missing.append(f"limit = {limit}")
    if missing:
        raise ConfigError("this laptop does not support " + " and ".join(missing)
                          + (" (done: " + "; ".join(done) + ")" if done else ""))
    return done


def status(sys_dir: Path | None = None, config_path: Path | None = None) -> dict:
    try:
        config, error = load_config(config_path), None
    except (ConfigError, OSError) as exc:
        config, error = None, str(exc)
    return {"batteries": batteries(sys_dir), "config": config,
            "config_file": str(config_path or CONFIG), "config_error": error}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ai-battery-charge", description=__doc__.split("\n\n")[0])
    ap.add_argument("command", nargs="?", choices=("status", "apply"), default="status")
    args = ap.parse_args(argv)
    if args.command == "status":
        print(json.dumps(status(), indent=1, ensure_ascii=False))
        return 0
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"ai-battery-charge: {CONFIG}: {exc}", file=sys.stderr)
        return 2                        # battery-charge.service: do not retry
    except OSError as exc:
        print(f"ai-battery-charge: {exc.strerror}: {exc.filename}", file=sys.stderr)
        return 1
    if config is None:
        print(f"ai-battery-charge: {CONFIG} does not exist; nothing to do")
        return 0
    try:
        for line in apply(config):
            print(line)
    except ConfigError as exc:
        print(f"ai-battery-charge: {CONFIG}: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ai-battery-charge: {exc.strerror}: {exc.filename}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
