"""MCP server: read-only view of NetworkManager.

Uses `nmcli` in terse mode (-t), without a shell, and never with
--show-secrets. On top of that, saved-connection settings are filtered to an
allow-list of keys, wifi keys and passwords are dropped by name, and all
output passes through the redactor. Hardware (MAC) addresses are left out:
they identify the machine and are rarely needed for a diagnosis. Neighbouring
wifi networks are listed without their names.

Changing anything (connecting, editing a connection) belongs in a separate
server behind polkit. The firewall tool reads the nftables rule files and
the listening ports (firewall.py); the firewall itself is the user's.

Run as a stdio MCP server:  ai-mcp-network
"""

from __future__ import annotations

import logging
import re
import subprocess

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import firewall as _firewall
from .mcp_common import READ_ONLY, audit, setup_logging
from .redact import redact

TIMEOUT_SECONDS = 15
MAX_OUTPUT_BYTES = 1_000_000
MAX_WIFI = 20

DEVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,14}$")  # no leading "-": not an option
# Saved-connection settings worth showing for a diagnosis.
CONNECTION_PREFIXES = ("connection.", "ipv4.", "ipv6.", "802-11-wireless.",
                       "802-11-wireless-security.key-mgmt", "proxy.", "GENERAL.", "IP4.",
                       "IP6.", "DHCP4.", "DHCP6.")
# Never shown, whatever the prefix.
SENSITIVE_RE = re.compile(r"(?i)psk|password|passphrase|secret|wep-key|private-key|"
                          r"hwaddr|mac-address|bssid|cloned-mac")

UNESCAPE_RE = re.compile(r"\\(.)")
# A hardware address inside a value, e.g. the DHCP client identifier
# ("01:" + MAC). Not an IPv6 address: those have no run of six 2-digit groups
# delimited like this in practice.
MAC_RE = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5,6}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")


def _clean(value: str) -> str:
    return MAC_RE.sub("[MAC]", redact(value))

log = logging.getLogger("ai-mcp-network")

server = MCPServer(
    "network",
    instructions=(
        "Read-only view of NetworkManager: overall state and connectivity, "
        "network devices (wifi, ethernet, ...), their IP configuration and "
        "DNS, saved connections and visible wifi networks. Use it to diagnose "
        "network problems. It cannot connect or change anything, never shows "
        "wifi passwords, and shows neighbouring wifi networks without names. "
        "firewall shows whether the firewall is on, its rule files, and which "
        "listening ports the network can reach. Opening a port is the user's: "
        "suggest a file in /etc/nftables.d/ and `sudo systemctl reload nftables`."),
)


def _run(argv: list[str]) -> str:
    env = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8"}
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=TIMEOUT_SECONDS,
                              env=env, check=False)
    except FileNotFoundError as exc:
        raise ToolError("nmcli is not installed (NetworkManager, BLFS)") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"nmcli timed out after {TIMEOUT_SECONDS}s") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise ToolError(redact(err) or f"nmcli failed with exit code {proc.returncode}")
    return proc.stdout[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")


def _nmcli(*args: str) -> str:
    return _run(["nmcli", "--terse", "--colors", "no", *args])


def split_terse(line: str) -> list[str]:
    """Split one line of `nmcli -t` output: fields are separated by ':',
    and a ':' or '\\' inside a value is escaped with a backslash."""
    fields, cur, i = [], [], 0
    while i < len(line):
        c = line[i]
        if c == "\\" and i + 1 < len(line):
            cur.append(line[i + 1])
            i += 2
            continue
        if c == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    fields.append("".join(cur))
    return fields


def _rows(text: str, names: list[str]) -> list[dict]:
    rows = []
    for line in text.splitlines():
        if line:
            values = split_terse(line)
            rows.append({n.lower().replace("-", "_"): _clean(v)
                         for n, v in zip(names, values)})
    return rows


def _key_values(text: str, allowed: tuple[str, ...]) -> dict:
    """`nmcli -t ... show` output (key:value lines) as a dict, filtered."""
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep or not key.startswith(allowed) or SENSITIVE_RE.search(key):
            continue
        value = UNESCAPE_RE.sub(r"\1", value)  # terse mode may escape ':' and '\\'
        if value in ("", "--"):
            continue
        out[key] = _clean(value)
    return out


DEVICE_FIELDS = ["DEVICE", "TYPE", "STATE", "CONNECTION"]


@server.tool(annotations=READ_ONLY)
def network_status() -> dict:
    """Overall state: NetworkManager running, connectivity (full, limited,
    portal, none), wifi switched on, and every device with its state."""
    audit(log, "network_status")
    general = _rows(_nmcli("-f", "RUNNING,STATE,CONNECTIVITY,NETWORKING,WIFI-HW,WIFI",
                           "general", "status"),
                    ["RUNNING", "STATE", "CONNECTIVITY", "NETWORKING", "WIFI_HW", "WIFI"])
    devices = _rows(_nmcli("-f", ",".join(DEVICE_FIELDS), "device", "status"), DEVICE_FIELDS)
    return {"general": general[0] if general else {}, "devices": devices}


@server.tool(annotations=READ_ONLY)
def device_details(device: str) -> dict:
    """One device in detail: type, state, driver and firmware version,
    active connection, IP addresses, gateway, routes and DNS servers.
    `device` is an interface name from network_status, e.g. wlp3s0."""
    audit(log, "device_details", device=device)
    if not DEVICE_RE.match(device):
        raise ToolError(f"invalid device name: {device!r}")
    text = _nmcli("-f", "GENERAL,IP4,IP6,DHCP4", "device", "show", device)
    return _key_values(text, ("GENERAL.", "IP4.", "IP6.", "DHCP4."))


@server.tool(annotations=READ_ONLY)
def connections() -> list[dict]:
    """Saved connection profiles: name, type, device, whether it connects
    automatically and whether it is active now."""
    audit(log, "connections")
    fields = ["NAME", "TYPE", "DEVICE", "AUTOCONNECT", "ACTIVE"]
    return _rows(_nmcli("-f", ",".join(fields), "connection", "show"), fields)


@server.tool(annotations=READ_ONLY)
def connection_details(name: str) -> dict:
    """Settings of one saved connection (from `connections`): autoconnect,
    IPv4/IPv6 method, DNS, the wifi network and security type. Passwords
    and keys are never included."""
    audit(log, "connection_details", name=name)
    if not name or len(name) > 256 or "\n" in name:
        raise ToolError("invalid connection name")
    text = _nmcli("connection", "show", "id", name)
    return _key_values(text, CONNECTION_PREFIXES)


@server.tool(annotations=READ_ONLY)
def wifi_networks() -> dict:
    """Wifi networks seen in the last scan (no new scan): the connected one
    with its name, the others without names, by signal strength. Useful for
    weak signal and crowded channels."""
    audit(log, "wifi_networks")
    fields = ["IN-USE", "SSID", "SIGNAL", "SECURITY", "CHAN", "RATE"]
    rows = _rows(_nmcli("-f", ",".join(fields), "device", "wifi", "list", "--rescan", "no"),
                 fields)
    connected = [r for r in rows if r.get("in_use") == "*"]
    others = [{k: v for k, v in r.items() if k not in ("ssid", "in_use")}
              for r in rows if r.get("in_use") != "*"]
    others.sort(key=lambda r: -int(r.get("signal") or 0))
    for r in connected:
        r.pop("in_use", None)
    return {"connected": connected[0] if connected else None,
            "others": others[:MAX_WIFI], "others_total": len(others)}


def firewall_state() -> str:
    """nftables.service: active, inactive, failed (a broken rule file: the
    closed fallback is loaded) or "not installed"."""
    if not _firewall.installed():
        return "not installed"
    try:
        proc = subprocess.run(["systemctl", "is-active", "nftables.service"],
                              capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
                              env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return proc.stdout.strip() or "unknown"


@server.tool(annotations=READ_ONLY)
def firewall() -> dict:
    """The nftables firewall: whether nftables.service is active, the rule
    files (/etc/nftables.conf and /etc/nftables.d/*.nft), the ports they
    open, and every listening port with who can reach it (this computer
    only, the network, or blocked). Program names are not visible."""
    audit(log, "firewall")
    state = firewall_state()
    files = _firewall.rule_files() if state != "not installed" else {}
    opened = _firewall.openings(files)
    return {"service": state,
            "note": {"failed": "the rule files have an error: the closed fallback "
                               "ruleset is loaded (journalctl -u nftables)",
                     "inactive": "the firewall is off: nothing is filtered",
                     "not installed": "lpkg install nftables"}.get(state, ""),
            "files": files,
            "openings": opened,
            # failed: the closed fallback is loaded, the files' openings are not
            "listening": _firewall.reachability(_firewall.listening(),
                                                opened if state == "active" else [],
                                                state in ("active", "failed"))}


def main() -> None:
    setup_logging("ai-mcp-network")
    server.run()


if __name__ == "__main__":
    main()
