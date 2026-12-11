"""Disk health from smartctl's JSON (the keys as smartmontools' nvmeprint.cpp
and ataprint.cpp write them), and the health check's findings."""

import datetime as dt
import json
import subprocess

import pytest

from ai_agent import disks, health

NVME = {
    "json_format_version": [1, 0],
    "smartctl": {"version": [7, 4], "exit_status": 0},
    "device": {"name": "/dev/nvme0", "info_name": "/dev/nvme0", "type": "nvme", "protocol": "NVMe"},
    "model_name": "SAMSUNG MZAL81T0HDLB-00BLL",
    "serial_number": "S7XXNX0W123456",
    "smart_status": {"passed": True, "nvme": {"value": 0}},
    "nvme_smart_health_information_log": {
        "critical_warning": 0, "temperature": 38, "available_spare": 100,
        "available_spare_threshold": 10, "percentage_used": 2,
        "data_units_read": 21540321, "data_units_written": 19876543,
        "host_reads": 1, "host_writes": 1, "controller_busy_time": 1,
        "power_cycles": 412, "power_on_hours": 931, "unsafe_shutdowns": 27,
        "media_errors": 0, "num_err_log_entries": 0},
    "temperature": {"current": 38},
    "power_on_time": {"hours": 931},
}

ATA = {
    "smartctl": {"exit_status": 64},       # bit 6: the error log has entries
    "device": {"name": "/dev/sda", "type": "sat", "protocol": "ATA"},
    "model_family": "Crucial/Micron Client SSDs",
    "model_name": "CT1000MX500SSD1",
    "serial_number": "2112E000000",
    "wwn": {"naa": 5, "oui": 1, "id": 2},
    "smart_status": {"passed": True},
    "ata_smart_attributes": {"revision": 16, "table": [
        {"id": 5, "name": "Reallocated_Sector_Ct", "raw": {"value": 8, "string": "8"}},
        {"id": 197, "name": "Current_Pending_ECC_Count", "raw": {"value": 0, "string": "0"}},
        {"id": 202, "name": "Percent_Lifetime_Remain", "when_failed": "past",
         "raw": {"value": 95, "string": "95"}},
    ]},
    "temperature": {"current": 31},
    "power_on_time": {"hours": 20000},
}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


@pytest.fixture
def sysfs(tmp_path):
    s = tmp_path / "sys"
    (s / "class/nvme/nvme0").mkdir(parents=True)
    (s / "class/nvme/nvme-subsys0").mkdir(parents=True)
    write(s / "block/sda/removable", "0")
    write(s / "block/sdb/removable", "1")
    usb = tmp_path / "devices/pci0000:00/0000:00:14.0/usb2/2-1/block/sdc"
    write(usb / "removable", "0")
    (s / "block/sdc").symlink_to(usb)
    return s


def test_devices_are_the_internal_disks(sysfs):
    assert disks.devices(sysfs) == ["/dev/nvme0", "/dev/sda"]


def test_nvme_summary_has_no_serial_number():
    d = disks.summarize("/dev/nvme0", NVME)
    assert d == {
        "device": "/dev/nvme0", "model": "SAMSUNG MZAL81T0HDLB-00BLL", "protocol": "NVMe",
        "passed": True, "temperature": 38, "power_on_hours": 931, "smartctl_flags": [],
        "critical_warning": 0, "percentage_used": 2, "available_spare": 100,
        "available_spare_threshold": 10, "media_errors": 0, "unsafe_shutdowns": 27,
        "written_tb": 10.2, "temperature_warning": False}
    assert "S7XX" not in json.dumps(d)


def test_ata_summary():
    d = disks.summarize("/dev/sda", ATA)
    assert d["bad_sectors"] == {"reallocated": 8, "pending": 0}
    assert d["failing_attributes"] == ["Percent_Lifetime_Remain (past)"]
    assert d["smartctl_flags"] == ["the device error log has errors"]
    assert "2112E" not in json.dumps(d) and "wwn" not in d


def test_large_numbers_are_unknown():
    data = json.loads(json.dumps(NVME))
    data["nvme_smart_health_information_log"]["data_units_written"] = "huge"
    data["nvme_smart_health_information_log"]["percentage_used"] = True
    d = disks.summarize("/dev/nvme0", data)
    assert d["written_tb"] is None and d["percentage_used"] is None


def fake_run(outputs):
    def run(cmd):
        out, code = outputs[cmd[-1]]
        return subprocess.CompletedProcess(cmd, code, json.dumps(out), "")
    return run


def test_check(sysfs):
    failing = json.loads(json.dumps(NVME))
    failing["smartctl"]["exit_status"] = 8
    failing["smart_status"] = {"passed": False, "nvme": {"value": 4, "reliability_degraded": True}}
    failing["nvme_smart_health_information_log"]["critical_warning"] = 4
    no_sat = {"smartctl": {"exit_status": 2, "messages": [
        {"string": "Smartctl open device: /dev/sda failed: Permission denied", "severity": "error"}]}}
    r = disks.check(fake_run({"/dev/nvme0": (failing, 8), "/dev/sda": (no_sat, 2)}),
                    sysfs, tool="/usr/sbin/smartctl")
    assert [d["device"] for d in r["disks"]] == ["/dev/nvme0"]
    assert r["disks"][0]["smartctl_flags"] == ["SMART status: the disk is failing"]
    assert r["errors"] == ["/dev/sda: Smartctl open device: /dev/sda failed: Permission denied"]
    # A failed SMART command with the health status still read is a flag, not an error.
    partly = json.loads(json.dumps(NVME))
    partly["smartctl"]["exit_status"] = 4
    r = disks.check(fake_run({"/dev/nvme0": (partly, 4), "/dev/sda": ({"smartctl": {}}, 4)}),
                    sysfs, tool="/usr/sbin/smartctl")
    assert r["disks"][0]["smartctl_flags"] == ["a SMART command failed"]
    assert r["errors"] == ["/dev/sda: smartctl exited with 4"]


def test_check_without_smartctl(sysfs):
    r = disks.check(lambda cmd: pytest.fail("ran"), sysfs, tool="")
    assert r["disks"] == [] and r["errors"] == ["smartctl is not installed (smartmontools)"]


NOW = dt.datetime(2026, 12, 11, 6, 0, tzinfo=dt.timezone.utc)


def report(tmp_path, *summaries, checked="2026-12-11T03:00:00+00:00"):
    path = tmp_path / "report.json"
    disks.save({"checked": checked, "disks": list(summaries), "errors": []}, path)
    return path


def test_healthy_disk_gives_nothing(tmp_path):
    assert health.disk_health(report(tmp_path, disks.summarize("/dev/nvme0", NVME)), NOW) == []


def test_failing_disk_is_a_problem(tmp_path):
    d = disks.summarize("/dev/nvme0", NVME) | {"passed": False, "critical_warning": 4,
                                                 "smartctl_flags": ["SMART status: the disk is failing"]}
    (f,) = health.disk_health(report(tmp_path, d), NOW)
    assert (f["id"], f["severity"]) == ("disk:failing:/dev/nvme0", "problem")
    assert "critical warning 0x04" in f["detail"] and "Back up now" in f["detail"]


def test_summarize_masks_a_temperature_only_warning():
    """What smartctl reports for a hot NVMe disk: critical warning bit 1,
    passed false and exit bit 3. The MCP tool and the CLI must not say
    the disk is failing."""
    hot = json.loads(json.dumps(NVME))
    hot["nvme_smart_health_information_log"]["critical_warning"] = 2
    hot["smart_status"]["passed"] = False
    hot["smartctl"]["exit_status"] = 8
    d = disks.summarize("/dev/nvme0", hot)
    assert d["passed"] is True and d["temperature_warning"] is True
    assert d["smartctl_flags"] == []
    assert "FAILING" not in disks.describe(d) and "temperature outside" in disks.describe(d)
    hot["nvme_smart_health_information_log"]["critical_warning"] = 2 | 4   # and degraded
    d = disks.summarize("/dev/nvme0", hot)
    assert d["passed"] is False and "SMART status: the disk is failing" in d["smartctl_flags"]


def test_nvme_temperature_warning_is_not_a_failing_disk(tmp_path):
    """smartctl sets passed=False for any NVMe critical warning, also for
    bit 1 (temperature) alone."""
    d = disks.summarize("/dev/nvme0", NVME) | {"passed": False, "critical_warning": 2}
    (f,) = health.disk_health(report(tmp_path, d), NOW)
    assert (f["id"], f["severity"]) == ("disk:temperature:/dev/nvme0", "warning")
    d["critical_warning"] = 2 | 8                                 # hot and read-only
    (f,) = health.disk_health(report(tmp_path, d), NOW)
    assert f["id"] == "disk:failing:/dev/nvme0"


def test_attribute_failed_in_the_past_is_not_failing_now(tmp_path):
    # "Unknown_Attribute" contains "now"
    sata = disks.summarize("/dev/sda", ATA) | {"bad_sectors": {},
                                               "failing_attributes": ["Unknown_Attribute (past)"]}
    assert health.disk_health(report(tmp_path, sata), NOW) == []
    sata["failing_attributes"] = ["Reallocated_Sector_Ct (now)"]
    (f,) = health.disk_health(report(tmp_path, sata), NOW)
    assert f["id"] == "disk:failing:/dev/sda"


def test_worn_and_errors_are_warnings(tmp_path):
    worn = disks.summarize("/dev/nvme0", NVME) | {"percentage_used": 93, "media_errors": 2}
    sata = disks.summarize("/dev/sda", ATA)
    found = {f["id"]: f for f in health.disk_health(report(tmp_path, worn, sata), NOW)}
    assert set(found) == {"disk:worn:/dev/nvme0:9", "disk:errors:/dev/nvme0:2", "disk:errors:/dev/sda:8"}
    assert all(f["severity"] == "warning" for f in found.values())
    assert "93 %" in found["disk:worn:/dev/nvme0:9"]["detail"]
    assert "8 reallocated sectors" in found["disk:errors:/dev/sda:8"]["detail"]


def test_old_report_is_not_shown(tmp_path):
    d = disks.summarize("/dev/nvme0", NVME) | {"passed": False}
    assert health.disk_health(report(tmp_path, d, checked="2026-12-01T03:00:00+00:00"), NOW) == []
    assert health.disk_health(tmp_path / "none.json", NOW) == []


def test_main_prints_a_line(sysfs, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(disks, "SYS", sysfs)
    monkeypatch.setattr(disks, "REPORT", tmp_path / "r.json")
    monkeypatch.setattr(disks, "smartctl", lambda: "/usr/sbin/smartctl")
    monkeypatch.setattr(disks, "_run", fake_run({"/dev/nvme0": (NVME, 0), "/dev/sda": (ATA, 64)}))
    assert disks.main(["--save"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == ("/dev/nvme0 SAMSUNG MZAL81T0HDLB-00BLL: OK, used 2 %, media errors 0, "
                      "written 10.2 TB, 38 °C, 931 h")
    assert disks.load(tmp_path / "r.json")["disks"][1]["device"] == "/dev/sda"
