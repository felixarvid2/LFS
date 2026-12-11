"""The hardware MCP server against a fake /sys shaped like the Legion laptop."""

import asyncio
import os

import pytest

from ai_agent import battery
from ai_agent import mcp_hardware as mh


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


@pytest.fixture
def sysfs(tmp_path, monkeypatch):
    sys_ = tmp_path / "sys"
    monkeypatch.setattr(battery, "CONFIG", tmp_path / "battery-charge.conf")
    drivers = sys_ / "bus/pci/drivers"

    def pci(slot, vendor, device, cls, driver=None, runtime="active", boot_vga=None):
        d = sys_ / "bus/pci/devices" / slot
        write(d / "vendor", f"0x{vendor}")
        write(d / "device", f"0x{device}")
        write(d / "class", f"0x{cls}")
        write(d / "power/runtime_status", runtime)
        write(d / "power/runtime_suspended_time", "5000")
        write(d / "power/runtime_active_time", "100")
        if boot_vga is not None:
            write(d / "boot_vga", boot_vga)
        if driver:
            (drivers / driver).mkdir(parents=True, exist_ok=True)
            os.symlink(drivers / driver, d / "driver")

    pci("0000:01:00.0", "10de", "2d19", "030000", "nvidia", "suspended", "0")
    pci("0000:05:00.0", "1002", "15bf", "030000", "amdgpu", "active", "1")
    pci("0000:03:00.0", "10ec", "b852", "028000", "rtw89_8852be")
    pci("0000:06:00.0", "1022", "1502", "118000")            # NPU, no driver
    pci("0000:00:01.0", "1022", "14ea", "060000")            # host bridge

    usb = sys_ / "bus/usb/devices"
    write(usb / "1-3/idVendor", "0e8d")
    write(usb / "1-3/idProduct", "e616")
    write(usb / "1-3/product", "Wireless_Device")
    write(usb / "1-3/speed", "480")
    write(usb / "1-3/serial", "SECRET-SERIAL")
    (drivers / "btusb").mkdir(parents=True)
    (usb / "1-3/1-3:1.0").mkdir(parents=True)
    os.symlink(drivers / "btusb", usb / "1-3/1-3:1.0/driver")
    (usb / "1-3:1.0").mkdir()                                 # interface entry

    hw = sys_ / "class/hwmon/hwmon2"
    write(hw / "name", "k10temp")
    write(hw / "temp1_input", "61250")
    write(hw / "temp1_label", "Tctl")
    write(hw / "fan1_input", "2400")

    bat = sys_ / "class/power_supply/BAT0"
    for f, v in [("type", "Battery"), ("status", "Discharging"), ("capacity", "83"),
                 ("energy_full", "68000000"), ("energy_full_design", "80000000"),
                 ("cycle_count", "112"), ("power_now", "14500000")]:
        write(bat / f, v)
    write(sys_ / "class/power_supply/ADP0/type", "Mains")
    write(sys_ / "class/power_supply/ADP0/online", "0")

    for n, name, typ, soft in [(0, "phy0", "wlan", "0"), (1, "hci0", "bluetooth", "1")]:
        r = sys_ / f"class/rfkill/rfkill{n}"
        write(r / "name", name)
        write(r / "type", typ)
        write(r / "soft", soft)
        write(r / "hard", "0")

    write(sys_ / "firmware/acpi/platform_profile", "balanced")
    write(sys_ / "firmware/acpi/platform_profile_choices", "low-power balanced performance")
    cpu = sys_ / "devices/system/cpu/cpu0/cpufreq"
    write(cpu / "scaling_driver", "amd-pstate-epp")
    write(cpu / "scaling_governor", "powersave")
    write(cpu / "energy_performance_preference", "balance_power")
    write(cpu / "scaling_cur_freq", "2901000")

    proc = tmp_path / "proc"
    write(proc / "meminfo", "MemTotal:       16384000 kB\nMemFree:  1 kB\n"
                            "MemAvailable:    8192000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB")

    ids = tmp_path / "pci.ids"
    ids.write_text("# comment\n10de  NVIDIA Corporation\n\t2d19  GB206M [GeForce RTX 5060 Max-Q / Mobile]\n"
                   "\t\t17aa 3e9f  sub\n1002  Advanced Micro Devices, Inc. [AMD/ATI]\n"
                   "\t15bf  Phoenix1\nC 03  Display controller\n\t00  VGA\n")

    monkeypatch.setattr(mh, "SYS", sys_)
    monkeypatch.setattr(mh, "PROC", proc)
    monkeypatch.setattr(mh, "PCI_IDS", ids)
    return sys_


def test_tools_are_registered_read_only():
    tools = asyncio.run(mh.server.list_tools())
    assert {t.name for t in tools} == {"pci_devices", "gpus", "usb_devices", "temperatures",
                                       "battery", "radios", "power", "memory_and_disk",
                                       "printers", "disk_health"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_pci_devices_and_missing_drivers(sysfs):
    devs = {d["slot"]: d for d in mh.pci_devices()}
    assert devs["0000:03:00.0"]["driver"] == "rtw89_8852be"
    assert devs["0000:03:00.0"]["class"] == "network"
    assert devs["0000:01:00.0"]["name"] == "GB206M [GeForce RTX 5060 Max-Q / Mobile]"
    assert devs["0000:01:00.0"]["vendor"] == "NVIDIA Corporation"
    missing = mh.pci_devices(only_without_driver=True)
    assert [d["slot"] for d in missing] == ["0000:06:00.0"]    # NPU, not the bridge


def test_gpus(sysfs):
    gpus = {d["driver"]: d for d in mh.gpus()}
    assert set(gpus) == {"nvidia", "amdgpu"}
    assert gpus["nvidia"]["runtime_pm"] == "suspended"
    assert gpus["amdgpu"]["boot_vga"] is True and gpus["nvidia"]["boot_vga"] is False
    assert gpus["nvidia"]["runtime_suspended_ms"] == 5000


def test_usb_devices_without_serial(sysfs):
    devs = mh.usb_devices()
    assert devs == [{"bus_port": "1-3", "vendor_id": "0e8d", "product_id": "e616",
                     "manufacturer": None, "product": "Wireless_Device",
                     "speed_mbps": "480", "drivers": ["btusb"]}]
    assert "SECRET-SERIAL" not in repr(devs)


def test_temperatures(sysfs):
    assert mh.temperatures() == [
        {"chip": "k10temp", "sensor": "Tctl", "celsius": 61.2},
        {"chip": "k10temp", "sensor": "fan1", "rpm": 2400}]


def test_battery(sysfs):
    b = mh.battery()
    assert b["ac_online"] is False
    assert b["batteries"][0] == {
        "name": "BAT0", "status": "Discharging", "capacity_percent": 83,
        "health_percent": 85.0, "cycle_count": 112, "power_watts": 14.5,
        "charge_limit_percent": None, "charge_mode": None, "charge_modes": None}
    assert b["charge_setting"] is None


def test_radios_and_power(sysfs):
    assert mh.radios()[1] == {"name": "hci0", "type": "bluetooth",
                              "soft_blocked": True, "hard_blocked": False}
    p = mh.power()
    assert p["platform_profile"] == "balanced"
    assert p["platform_profile_choices"] == ["low-power", "balanced", "performance"]
    assert p["cpu_mhz_now"] == 2901


def test_memory_pressure_swap_and_zram(sysfs, tmp_path):
    proc = tmp_path / "proc"
    write(proc / "pressure/memory", "some avg10=12.50 avg60=4.10 avg300=1.00 total=123\n"
                                    "full avg10=3.25 avg60=1.00 avg300=0.20 total=45")
    write(proc / "swaps", "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
                          "/dev/nvme0n1p3                          partition\t16777212\t0\t\t-2\n"
                          "/dev/zram0                              partition\t8388604\t2097152\t\t100")
    z = tmp_path / "sys/block/zram0"
    write(z / "mm_stat", "2147483648 715827882 754974720 0 754974720 1000 0 12 12")
    write(z / "comp_algorithm", "lzo lzo-rle lz4 [zstd]")
    write(z / "disksize", str(8 * 1024 ** 3))
    m = mh.memory_and_disk()
    assert m["pressure"] == {"some_avg10": 12.5, "some_avg60": 4.1, "full_avg10": 3.25, "full_avg60": 1.0}
    assert m["swaps"][1] == {"device": "/dev/zram0", "type": "partition", "size_gib": 8.0,
                             "used_gib": 2.0, "priority": 100}
    assert m["swaps"][0]["priority"] == -2
    assert m["zram"] == [{"device": "zram0", "algorithm": "zstd", "disksize_gib": 8.0,
                          "stored_gib": 2.0, "memory_used_gib": 0.7, "ratio": 3.0}]


def test_memory_and_disk(sysfs):
    m = mh.memory_and_disk()
    assert m["memory_gib"]["MemTotal"] == 15.62
    assert m["memory_gib"]["MemAvailable"] == 7.81
    assert m["disks"][0]["mount"] == "/"


def test_empty_sysfs(tmp_path, monkeypatch):
    """A machine (or sandbox) without these files gives empty answers, not errors."""
    monkeypatch.setattr(mh, "SYS", tmp_path)
    monkeypatch.setattr(mh, "PCI_IDS", tmp_path / "none")
    assert mh.pci_devices() == [] and mh.usb_devices() == [] and mh.radios() == []
    assert mh.battery() == {"batteries": [], "ac_online": None}
    assert mh.power()["platform_profile"] is None
