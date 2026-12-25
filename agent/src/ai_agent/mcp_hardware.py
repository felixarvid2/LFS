"""MCP server: read-only view of the hardware, from /sys and /proc.

Everything is read straight from sysfs and procfs rather than through lspci,
lsusb, sensors or nvidia-smi: the agent's sandbox has PrivateDevices=yes, so
tools that open /dev nodes do not work there, while /sys and /proc stay
readable. Serial numbers and MAC addresses are never read. Printers are the
exception: they come from CUPS (lpstat over its socket).

Run as a stdio MCP server:  ai-mcp-hardware
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import battery as _battery
from . import disks as _disks
from . import printers as _printers
from .mcp_common import READ_ONLY, audit, setup_logging

SYS = Path("/sys")
# Written at every start by gpu-mode (recipes/gpu-mode).
GPU_MODE = Path("/run/gpu-mode/boot")
PROC = Path("/proc")
# hwdata's location (LFS/BLFS) first, then where Debian-based distros keep it.
PCI_IDS = next((p for p in (Path("/usr/share/hwdata/pci.ids"), Path("/usr/share/misc/pci.ids"))
                if p.is_file()), Path("/usr/share/hwdata/pci.ids"))
DISK_MOUNTS = ("/", "/boot/efi")

log = logging.getLogger("ai-mcp-hardware")

server = MCPServer(
    "hardware",
    instructions=(
        "Read-only view of the machine's hardware from /sys and /proc: "
        "temperatures and fans, battery, wifi/bluetooth radios (rfkill), power "
        "profile, PCI and USB devices with the kernel driver in use, whether "
        "each GPU is active or runtime-suspended, memory and disk space. Use "
        "it to diagnose drivers, overheating, battery drain and the hybrid "
        "AMD/NVIDIA graphics, printers with their queued jobs (CUPS), and the "
        "disks' SMART health (disk_health) when a disk may be failing. It "
        "cannot change anything itself: the battery's charge limit is set in "
        "/etc/battery-charge.conf with the changes server, then restart "
        "battery-charge.service with the actions server."),
)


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


def _driver(dev: Path) -> str | None:
    link = dev / "driver"
    return os.path.basename(os.readlink(link)) if link.is_symlink() else None


def _pci_names(wanted: set[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Vendor and device names from hwdata's pci.ids, for the given ids."""
    names: dict[tuple[str, str], str] = {}
    vendors = {v for v, _ in wanted}
    try:
        lines = PCI_IDS.read_text(errors="replace").splitlines()
    except OSError:
        return names
    vendor = None
    for line in lines:
        if not line or line.startswith("#"):
            continue
        if line.startswith("C "):  # device classes follow: done
            break
        if not line.startswith("\t"):
            vid, _, name = line.partition("  ")
            vendor = vid if vid in vendors else None
            if vendor:
                names[(vendor, "")] = name
        elif vendor and not line.startswith("\t\t"):
            did, _, name = line.strip().partition("  ")
            if (vendor, did) in wanted:
                names[(vendor, did)] = name
    return names


PCI_CLASSES = {"0300": "VGA", "0302": "3D", "0380": "display", "0200": "ethernet",
               "0280": "network", "0403": "audio", "0108": "NVMe", "0c03": "USB",
               "0d11": "bluetooth", "1180": "signal processing", "0604": "PCI bridge",
               "0600": "host bridge", "0601": "ISA bridge", "0c05": "SMBus",
               "1200": "processing accelerator"}


def _pci_devices() -> list[dict]:
    devs = []
    for dev in sorted((SYS / "bus/pci/devices").glob("*")):
        vendor = (_read(dev / "vendor") or "").removeprefix("0x")
        device = (_read(dev / "device") or "").removeprefix("0x")
        cls = (_read(dev / "class") or "").removeprefix("0x")[:4]
        devs.append({"slot": dev.name, "class": PCI_CLASSES.get(cls, cls), "vendor_id": vendor,
                     "device_id": device, "driver": _driver(dev),
                     "runtime_pm": _read(dev / "power/runtime_status")})
    names = _pci_names({(d["vendor_id"], d["device_id"]) for d in devs})
    for d in devs:
        d["vendor"] = names.get((d["vendor_id"], ""))
        d["name"] = names.get((d["vendor_id"], d["device_id"]))
    return devs


@server.tool(annotations=READ_ONLY)
def pci_devices(only_without_driver: bool = False) -> list[dict]:
    """PCI devices with class, names, the kernel driver bound to each (None =
    no driver) and runtime power state (active/suspended)."""
    audit(log, "pci_devices", only_without_driver=only_without_driver)
    devs = _pci_devices()
    if only_without_driver:
        devs = [d for d in devs if d["driver"] is None and d["class"] not in
                ("PCI bridge", "host bridge", "ISA bridge")]
    return devs


def graphics_mode() -> str:
    """The mode this start got (recipes/gpu-mode); hybrid without a record."""
    return _read(GPU_MODE) or "hybrid"


@server.tool(annotations=READ_ONLY)
def gpus() -> list[dict]:
    """The graphics cards: driver, whether the card is awake (active) or
    runtime-suspended, and which one boots the display (boot_vga). On the
    hybrid laptop the NVIDIA card should be 'suspended' when nothing uses it.
    graphics_mode is what the user chose with gpu-mode or in the system panel:
    hybrid; amd (the NVIDIA card is switched off and not listed, so no CUDA,
    prime-run or local model); nvidia (NVIDIA draws the desktop and never
    sleeps). Only the user can change it: `sudo gpu-mode set hybrid` and a
    restart."""
    audit(log, "gpus")
    out = []
    mode = graphics_mode()
    for d in _pci_devices():
        if d["class"] not in ("VGA", "3D", "display"):
            continue
        dev = SYS / "bus/pci/devices" / d["slot"]
        d["boot_vga"] = _read(dev / "boot_vga") == "1"
        d["runtime_suspended_ms"] = _int(dev / "power/runtime_suspended_time")
        d["runtime_active_ms"] = _int(dev / "power/runtime_active_time")
        d["d3cold_allowed"] = _read(dev / "d3cold_allowed") == "1"
        d["graphics_mode"] = mode
        out.append(d)
    return out


@server.tool(annotations=READ_ONLY)
def usb_devices() -> list[dict]:
    """Connected USB devices: ids, manufacturer, product, speed and the
    drivers of their interfaces. Serial numbers are not read."""
    audit(log, "usb_devices")
    out = []
    for dev in sorted((SYS / "bus/usb/devices").glob("*")):
        vid = _read(dev / "idVendor")
        if vid is None:  # an interface, not a device
            continue
        drivers = sorted({d for i in dev.glob(f"{dev.name}:*") if (d := _driver(i))})
        out.append({"bus_port": dev.name, "vendor_id": vid,
                    "product_id": _read(dev / "idProduct"),
                    "manufacturer": _read(dev / "manufacturer"),
                    "product": _read(dev / "product"),
                    "speed_mbps": _read(dev / "speed"), "drivers": drivers})
    return out


@server.tool(annotations=READ_ONLY)
def temperatures() -> list[dict]:
    """Temperature sensors (°C) and fans (rpm) from hwmon: CPU (k10temp),
    GPUs (amdgpu; nvidia only through its own tools), NVMe, wifi, ACPI."""
    audit(log, "temperatures")
    out = []
    for hw in sorted((SYS / "class/hwmon").glob("hwmon*")):
        chip = _read(hw / "name")
        for f in sorted(hw.glob("temp*_input")):
            value = _int(f)
            if value is None:
                continue
            base = f.name.removesuffix("_input")
            entry = {"chip": chip, "sensor": _read(hw / f"{base}_label") or base,
                     "celsius": round(value / 1000, 1)}
            crit = _int(hw / f"{base}_crit")
            if crit:
                entry["critical_celsius"] = round(crit / 1000, 1)
            out.append(entry)
        for f in sorted(hw.glob("fan*_input")):
            base = f.name.removesuffix("_input")
            out.append({"chip": chip, "sensor": _read(hw / f"{base}_label") or base,
                        "rpm": _int(f)})
    return out


@server.tool(annotations=READ_ONLY)
def battery() -> dict:
    """Battery and charger: charge in percent, charging state, health (full
    capacity compared with design capacity), cycles, current power draw, and
    the charge limit: charge_mode long-life (Lenovo's conservation mode, stops
    at about 80 %) or charge_limit_percent. The setting is kept in
    /etc/battery-charge.conf (charge_setting), which you may change with the
    changes server ("mode = long-life", or "limit = 80" where the laptop has
    charge_limit_percent), then restart battery-charge.service."""
    audit(log, "battery")
    result: dict = {"batteries": [], "ac_online": None}
    charge = {b["name"]: b for b in _battery.batteries(SYS)}
    for ps in sorted((SYS / "class/power_supply").glob("*")):
        kind = _read(ps / "type")
        if kind == "Mains":
            result["ac_online"] = _read(ps / "online") == "1"
        elif kind == "Battery":
            full = _int(ps / "energy_full") or _int(ps / "charge_full")
            design = _int(ps / "energy_full_design") or _int(ps / "charge_full_design")
            power = _int(ps / "power_now")
            result["batteries"].append({
                "name": ps.name, "status": _read(ps / "status"),
                "capacity_percent": _int(ps / "capacity"),
                "health_percent": round(100 * full / design, 1) if full and design else None,
                "cycle_count": _int(ps / "cycle_count"),
                "power_watts": round(power / 1e6, 2) if power is not None else None,
                "charge_limit_percent": _int(ps / "charge_control_end_threshold"),
                "charge_mode": charge.get(ps.name, {}).get("mode"),
                "charge_modes": charge.get(ps.name, {}).get("modes"),
            })
    if result["batteries"]:
        st = _battery.status(SYS)
        result["charge_setting"] = st["config"]
        if st["config_error"]:
            result["charge_setting_error"] = st["config_error"]
    return result


@server.tool(annotations=READ_ONLY)
def disk_health() -> dict:
    """SMART health of the internal disks, from the daily check
    (ai-disk-health.timer, which runs smartctl as root): passed, NVMe wear
    (percentage_used of the rated endurance), spare blocks, media errors,
    TB written, temperature, power-on hours; for SATA disks the bad sector
    counts. "checked" says when. No serial numbers. temperature_warning
    true with passed true: the NVMe disk was only too hot (or cold) at the
    check, which smartctl itself reports as FAILED; the disk is not failing."""
    audit(log, "disk_health")
    report = _disks.load()
    if report is None:
        return {"disks": [], "errors": [],
                "note": "No SMART report yet: ai-disk-health.timer runs daily "
                        "(the user can run: sudo systemctl start ai-disk-health)"}
    return report


@server.tool(annotations=READ_ONLY)
def radios() -> list[dict]:
    """Wifi, Bluetooth and other radios (rfkill): blocked in software
    (switched off) or in hardware (a switch or the firmware)."""
    audit(log, "radios")
    return [{"name": _read(r / "name"), "type": _read(r / "type"),
             "soft_blocked": _read(r / "soft") == "1", "hard_blocked": _read(r / "hard") == "1"}
            for r in sorted((SYS / "class/rfkill").glob("rfkill*"))]


@server.tool(annotations=READ_ONLY)
def power() -> dict:
    """Power settings: the firmware's platform profile (Lenovo: low-power,
    balanced, performance) and the CPU frequency governor and energy
    preference."""
    audit(log, "power")
    cpu = SYS / "devices/system/cpu/cpu0/cpufreq"
    choices = _read(SYS / "firmware/acpi/platform_profile_choices")
    return {
        "platform_profile": _read(SYS / "firmware/acpi/platform_profile"),
        "platform_profile_choices": choices.split() if choices else None,
        "cpu_driver": _read(cpu / "scaling_driver"),
        "cpu_governor": _read(cpu / "scaling_governor"),
        "cpu_energy_preference": _read(cpu / "energy_performance_preference"),
        "cpu_mhz_now": (lambda k: round(k / 1000) if k else None)(_int(cpu / "scaling_cur_freq")),
    }


@server.tool(annotations=READ_ONLY)
def memory_and_disk() -> dict:
    """Memory and swap use, and free space on / and /boot/efi. (/home is on
    the same btrfs file system as / and is hidden from the agent.) Also
    memory pressure (PSI: the share of time programs waited for memory over
    the last 10 and 60 seconds; "full" means everything waited, and a
    sustained full above a few percent is what makes the desktop stutter;
    systemd-oomd acts on it), each swap device with its priority (zram, the
    compressed swap in memory, is used first), and zram's compression."""
    audit(log, "memory_and_disk")
    mem = {}
    for line in (_read(PROC / "meminfo") or "").splitlines():
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            mem[key] = round(int(value.split()[0]) / 1024 / 1024, 2)  # GiB
    disks = []
    for mount in DISK_MOUNTS:
        try:
            st = os.statvfs(mount)
        except OSError:
            continue
        gib = st.f_frsize / 1024 ** 3
        disks.append({"mount": mount, "size_gib": round(st.f_blocks * gib, 1),
                      "free_gib": round(st.f_bavail * gib, 1)})
    return {"memory_gib": mem, "disks": disks, "pressure": _pressure(),
            "swaps": _swaps(), "zram": _zram()}


def _pressure() -> dict | None:
    """/proc/pressure/memory: "some avg10=1.23 avg60=... total=..." and the
    same for "full"."""
    text = _read(PROC / "pressure/memory")
    if not text:
        return None
    out = {}
    for line in text.splitlines():
        kind, *fields = line.split()
        for f in fields:
            key, _, value = f.partition("=")
            if key in ("avg10", "avg60"):
                try:
                    out[f"{kind}_{key}"] = float(value)
                except ValueError:
                    pass
    return out or None


def _swaps() -> list[dict]:
    out = []
    for line in (_read(PROC / "swaps") or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) != 5:
            continue
        name, kind, size, used, prio = parts
        try:
            out.append({"device": name, "type": kind,
                        "size_gib": round(int(size) / 1024 ** 2, 2),
                        "used_gib": round(int(used) / 1024 ** 2, 2), "priority": int(prio)})
        except ValueError:
            continue
    return out


def _zram() -> list[dict]:
    """mm_stat: original size, compressed size, memory used (bytes) ...
    (Documentation/admin-guide/blockdev/zram.rst)."""
    out = []
    for dev in sorted((SYS / "block").glob("zram*")):
        fields = (_read(dev / "mm_stat") or "").split()
        if len(fields) < 3 or not all(f.isdigit() for f in fields[:3]):
            continue
        orig, compr, used = (int(f) for f in fields[:3])
        algo = _read(dev / "comp_algorithm") or ""
        chosen = next((w.strip("[]") for w in algo.split() if w.startswith("[")), None)
        out.append({"device": dev.name, "algorithm": chosen,
                    "disksize_gib": round((_int(dev / "disksize") or 0) / 1024 ** 3, 2),
                    "stored_gib": round(orig / 1024 ** 3, 2),
                    "memory_used_gib": round(used / 1024 ** 3, 2),
                    # Meaningless until something is stored.
                    "ratio": round(orig / compr, 1) if compr and orig >= 2 ** 20 else None})
    return out


@server.tool(annotations=READ_ONLY)
def printers() -> dict:
    """Printers known to CUPS: the default, whether each is idle, printing or
    stopped (and why: the printer's message and state reasons such as
    media-empty or offline-report), whether it accepts jobs, and the jobs
    waiting (id, owner, size, when; never the document's name). A stopped
    printer is started again with cupsenable NAME by a member of lpadmin."""
    audit(log, "printers")
    return _printers.status()


def main() -> None:
    setup_logging("ai-mcp-hardware")
    server.run()


if __name__ == "__main__":
    main()
