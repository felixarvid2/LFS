import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ai_agent import mcp_systemd as ms


@pytest.fixture
def fake_run(monkeypatch):
    calls = []
    outputs = {}

    def run(argv):
        calls.append(argv)
        for key, out in outputs.items():
            if key in " ".join(argv):
                return out
        return ""

    monkeypatch.setattr(ms, "_run", run)
    return calls, outputs


def test_tools_are_registered_read_only():
    tools = asyncio.run(ms.server.list_tools())
    names = {t.name for t in tools}
    assert names == {"list_units", "failed_units", "unit_status", "journal",
                     "boot_performance", "system_state", "health_check"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_failed_units(fake_run):
    calls, outputs = fake_run
    outputs["--failed"] = ("● NetworkManager.service loaded failed failed Network Manager\n"
                           "  foo.mount loaded failed failed Foo password=hunter2\n")
    units = ms.failed_units()
    assert units[0] == {"unit": "NetworkManager.service", "load": "loaded",
                        "active": "failed", "sub": "failed", "description": "Network Manager"}
    assert units[1]["description"] == "Foo password=[REDACTED]"


def test_unit_name_validation(fake_run):
    for bad in ["../etc", "foo;rm -rf /", "-H host", "a b", ""]:
        with pytest.raises(ToolError):
            ms.unit_status(bad)


def test_unit_status(fake_run):
    calls, outputs = fake_run
    outputs["systemctl show"] = "Id=sshd.service\nActiveState=active\nLoadState=loaded\n"
    outputs["journalctl"] = json.dumps({"MESSAGE": "Server listening", "PRIORITY": "6",
                                        "__REALTIME_TIMESTAMP": "1796000000000000",
                                        "_SYSTEMD_UNIT": "sshd.service"})
    result = ms.unit_status("sshd.service", log_lines=5)
    assert result["properties"]["ActiveState"] == "active"
    assert result["recent_log"][0]["message"] == "Server listening"
    assert result["recent_log"][0]["priority"] == 6
    show = calls[0]
    assert show[:3] == ["systemctl", "show", "--no-pager"] and show[-2:] == ["--", "sshd.service"]


def test_unit_not_found(fake_run):
    calls, outputs = fake_run
    outputs["systemctl show"] = "Id=nope.service\nLoadState=not-found\n"
    with pytest.raises(ToolError, match="not found"):
        ms.unit_status("nope.service")


def test_journal_arguments_and_redaction(fake_run):
    calls, outputs = fake_run
    outputs["journalctl"] = "\n".join([
        json.dumps({"MESSAGE": "wpa: psk=abc", "PRIORITY": "4"}),
        "not json",
        json.dumps({"MESSAGE": [104, 105], "PRIORITY": "3"}),
    ])
    entries = ms.journal(unit="NetworkManager.service", priority="warning", since="-2h",
                         lines=10000, grep="wlan0")
    argv = calls[0]
    assert "--lines=500" in argv
    assert "--unit=NetworkManager.service" in argv
    assert "--since=-2h" in argv and "--grep=wlan0" in argv and "--priority=warning" in argv
    assert [e["message"] for e in entries] == ["wpa: psk=[REDACTED]", "hi"]


@pytest.mark.parametrize("since", ["$(reboot)", "--all", "1 hour ago; ls"])
def test_journal_rejects_bad_since(fake_run, since):
    with pytest.raises(ToolError):
        ms.journal(since=since)


def test_boot_performance(fake_run):
    calls, outputs = fake_run
    outputs["analyze time"] = "Startup finished in 3.1s (kernel) + 5.2s (userspace) = 8.3s\n"
    outputs["analyze blame"] = "2.345s NetworkManager-wait-online.service\n1min 2.1s slow.service\n"
    result = ms.boot_performance()
    assert result["slowest_units"] == [
        {"time": "2.345s", "unit": "NetworkManager-wait-online.service"},
        {"time": "1min 2.1s", "unit": "slow.service"}]


def test_audit_lines_go_to_the_journal_socket(tmp_path):
    """goose swallows MCP stderr, so the audit trail must reach the syslog
    socket (journald) on its own."""
    import logging
    import socket

    path = str(tmp_path / "log")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(path)
    sock.settimeout(2)
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        ms._setup_logging(path)
        ms._audit("unit_status", unit="sshd.service", lines=None)
        data = sock.recv(4096).decode()
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:], root.level = saved[0], saved[1]
        sock.close()
    assert 'ai-mcp-systemd: tool=unit_status args={"unit": "sshd.service"}' in data


def test_logging_falls_back_to_stderr_without_a_socket(tmp_path):
    import logging

    root = logging.getLogger()
    saved = root.handlers[:], root.level
    try:
        ms._setup_logging(str(tmp_path / "missing"))
        assert [type(h) for h in root.handlers] == [logging.StreamHandler]
    finally:
        root.handlers[:], root.level = saved[0], saved[1]


def test_system_state(fake_run):
    calls, outputs = fake_run
    outputs["is-system-running"] = "degraded\n"
    outputs["--failed"] = "● a.service loaded failed failed A\n"
    state = ms.system_state()
    assert state["system_state"] == "degraded"
    assert state["failed_units"] == 1
    assert state["kernel"]
