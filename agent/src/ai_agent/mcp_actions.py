"""MCP server: the few things the agent may change, each allowed by polkit.

    restart_service     systemctl restart, for services not on the deny list
    connect_network     bring a saved NetworkManager connection up
    disconnect_network  bring a saved NetworkManager connection down
    rescan_wifi         ask NetworkManager to scan for wifi networks
    set_power_profile   power-saver, balanced or performance (power-profiles-daemon)

The agent runs as the user "ai", which has no rights of its own. polkit
decides, with the rule system/polkit/50-ai-actions.rules: it says yes to
exactly these actions and no to everything else systemd, NetworkManager and
power-profiles-daemon ask it about. This server checks the same deny list first (read from a copy
of that rule, so the two cannot disagree) to give the agent a clear answer,
and records every call with the reason the agent gave.

None of these change files, so no snapshot is taken; the snapshot server's
create_snapshot is for changes to files. New connections and passwords are
deliberately out of reach: a wifi password would pass through the model.

Run as a stdio MCP server:  ai-mcp-actions
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import subprocess
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .mcp_common import audit, setup_logging
from .mcp_network import split_terse
from .redact import redact

# A world-readable copy of the polkit rule (/etc/polkit-1/rules.d is not
# readable by "ai"); install-agent.sh puts both in place.
RULES = Path(os.environ.get("AI_ACTIONS_RULES", "/usr/share/ai/50-ai-actions.rules"))
RESTART_TIMEOUT = 90
NM_TIMEOUT = 45
MAX_REASON = 300
SERVICE_RE = re.compile(r"^[A-Za-z0-9:_.@\-]{1,240}\.service$")

CHANGES = ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                          idempotentHint=False, openWorldHint=False)
# A wifi scan changes nothing, so it may run without asking.
HARMLESS = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                           idempotentHint=True, openWorldHint=False)

log = logging.getLogger("ai-mcp-actions")

server = MCPServer(
    "actions",
    instructions=(
        "The few changes you may make to the system, each allowed by polkit: "
        "restart a system service, bring a saved network connection up or "
        "down, scan for wifi, switch the power profile (power-saver, balanced, "
        "performance). Always give the reason: it is logged. Diagnose "
        "first with the read-only servers (systemd, network). You cannot start, "
        "stop or enable services, restart the login screen, D-Bus, polkit or "
        "core systemd services, or create connections and enter passwords: "
        "tell the user the command to run instead."),
)


class PolicyError(Exception):
    pass


def _rule_list(text: str, name: str) -> list[str]:
    m = re.search(rf"var {name} = (\[.*?\]);", text, re.S)
    if not m:
        raise PolicyError(f"{name} not found in the polkit rule")
    return json.loads(m.group(1))


def load_policy(path: Path | None = None) -> tuple[list[str], list[str]]:
    """(denied patterns, allowed exceptions) from the polkit rule."""
    path = path or RULES
    try:
        text = path.read_text()
    except OSError as exc:
        raise PolicyError(f"cannot read {path}: {exc.strerror}") from None
    return _rule_list(text, "AI_DENIED_UNITS"), _rule_list(text, "AI_ALLOWED_UNITS")


def may_restart(unit: str, policy: tuple[list[str], list[str]]) -> bool:
    """The same decision as aiMayRestart() in the polkit rule."""
    denied, allowed = policy
    if not SERVICE_RE.match(unit):
        return False
    if unit in allowed:
        return True
    return not any(fnmatch.fnmatchcase(unit, p) for p in denied)


def _run(argv: list[str], timeout: int) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8",
           "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": ""}
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                              env=env, check=False)
    except FileNotFoundError as exc:
        raise ToolError(f"{argv[0]} is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{argv[0]} did not finish within {timeout}s") from exc


def _failed(proc: subprocess.CompletedProcess, what: str) -> ToolError:
    err = redact(proc.stderr.strip()) or f"exit code {proc.returncode}"
    if re.search(r"(?i)access denied|not authorized|insufficient privileges", err):
        return ToolError(f"{what}: polkit refused ({err})")
    return ToolError(f"{what}: {err}")


def _reason(reason: str) -> str:
    reason = " ".join(reason.split())[:MAX_REASON]
    if not reason:
        raise ToolError("give a reason: it is recorded in the journal")
    return reason


def _unit_state(unit: str) -> dict:
    proc = _run(["systemctl", "show", "--property=Id,LoadState,ActiveState,SubState,Result",
                 "--", unit], 15)
    if proc.returncode != 0:
        raise _failed(proc, f"cannot look up {unit}")
    return dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)


@server.tool(annotations=CHANGES)
def restart_service(unit: str, reason: str) -> dict:
    """Restart a system service (e.g. NetworkManager.service, bluetooth.service,
    cups.service) and return its state afterwards. Not allowed for the login
    screen, D-Bus, polkit, most systemd-* services, getty, sshd or the
    agent's own services. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "restart_service", unit=unit, reason=reason)
    try:
        policy = load_policy()
    except PolicyError as exc:
        raise ToolError(str(exc)) from None
    if not SERVICE_RE.match(unit) or unit.startswith("-"):
        raise ToolError(f"not a service name: {unit!r} (it must end in .service)")

    def check(name: str) -> None:
        if not may_restart(name, policy):
            raise ToolError(f"{name} may not be restarted by the agent; ask the user "
                            f"to run: sudo systemctl restart {name}")

    check(unit)
    state = _unit_state(unit)
    if state.get("LoadState") != "loaded":
        raise ToolError(f"{unit} is not loaded ({state.get('LoadState', 'unknown')})")
    real = state.get("Id", unit)
    check(real)    # an alias may point at a denied unit
    proc = _run(["systemctl", "restart", "--no-ask-password", "--", real], RESTART_TIMEOUT)
    if proc.returncode != 0:
        raise _failed(proc, f"restart of {real} failed")
    after = _unit_state(real)
    log.info("restarted %s: %s/%s", real, after.get("ActiveState"), after.get("SubState"))
    return {"unit": real, "active_state": after.get("ActiveState"),
            "sub_state": after.get("SubState"), "result": after.get("Result")}


def _saved_connections() -> list[dict]:
    proc = _run(["nmcli", "--terse", "--colors", "no", "-f", "NAME,TYPE,DEVICE",
                 "connection", "show"], NM_TIMEOUT)
    if proc.returncode != 0:
        raise _failed(proc, "cannot list connections")
    rows = []
    for line in proc.stdout.splitlines():
        parts = split_terse(line)
        if len(parts) == 3:
            rows.append({"name": parts[0], "type": parts[1], "device": parts[2] or None})
    return rows


def _saved(name: str) -> dict:
    if not name or name.startswith("-") or len(name) > 200:
        raise ToolError(f"invalid connection name: {name!r}")
    for row in _saved_connections():
        if row["name"] == name:
            return row
    raise ToolError(f"no saved connection called {name!r}. Only saved connections can "
                    "be used; a new network must be added by the user (it needs a password)")


@server.tool(annotations=CHANGES)
def connect_network(connection: str, reason: str) -> dict:
    """Bring up a saved NetworkManager connection by its name, as listed by the
    network server's `connections` tool (a known wifi network, wired profile,
    VPN). Waits until it is up. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "connect_network", connection=connection, reason=reason)
    _saved(connection)
    proc = _run(["nmcli", "--wait", str(NM_TIMEOUT - 5), "connection", "up", "id", connection],
                NM_TIMEOUT)
    if proc.returncode != 0:
        raise _failed(proc, f"could not bring up {connection!r}")
    row = _saved(connection)
    return {"connection": connection, "device": row["device"], "active": row["device"] is not None}


@server.tool(annotations=CHANGES)
def disconnect_network(connection: str, reason: str) -> dict:
    """Bring down an active saved connection (e.g. a VPN, or wifi to switch to
    another network). The connection stays saved. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "disconnect_network", connection=connection, reason=reason)
    row = _saved(connection)
    if row["device"] is None:
        return {"connection": connection, "active": False, "note": "it was not active"}
    proc = _run(["nmcli", "connection", "down", "id", connection], NM_TIMEOUT)
    if proc.returncode != 0:
        raise _failed(proc, f"could not bring down {connection!r}")
    return {"connection": connection, "active": False}


@server.tool(annotations=HARMLESS)
def rescan_wifi() -> dict:
    """Ask NetworkManager to scan for wifi networks now. Read the result with
    the network server's `wifi_networks` a few seconds later."""
    audit(log, "rescan_wifi")
    proc = _run(["nmcli", "device", "wifi", "rescan"], NM_TIMEOUT)
    if proc.returncode != 0:
        raise _failed(proc, "wifi scan failed")
    return {"scan": "requested"}


PPD = ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles",
       "org.freedesktop.UPower.PowerProfiles")
PROFILES = ("power-saver", "balanced", "performance")


def _ppd_property(name: str):
    proc = _run(["busctl", "--system", "--json=short", "get-property", *PPD, name], 15)
    if proc.returncode != 0:
        raise _failed(proc, "power-profiles-daemon did not answer (is it installed and running?)")
    try:
        return json.loads(proc.stdout)["data"]
    except (ValueError, KeyError, TypeError):
        raise ToolError("unexpected answer from power-profiles-daemon") from None


def _profiles() -> list[str]:
    out = []
    for p in _ppd_property("Profiles"):
        try:
            out.append(p["Profile"]["data"])
        except (KeyError, TypeError):
            continue
    return out


@server.tool(annotations=CHANGES)
def set_power_profile(profile: str, reason: str) -> dict:
    """Switch the power profile through power-profiles-daemon, the same as
    COSMIC's battery applet: power-saver (longest battery life, quieter fans),
    balanced, or performance (games, long builds; the fans get loud). On the
    Legion this also sets the firmware's platform profile (hardware server's
    `power`). Returns the profile now active. `reason` is recorded."""
    reason = _reason(reason)
    audit(log, "set_power_profile", profile=profile, reason=reason)
    if profile not in PROFILES:
        raise ToolError(f"unknown profile {profile!r}: one of {', '.join(PROFILES)}")
    available = _profiles()
    # An empty list means the answer could not be read: let the daemon decide.
    if available and profile not in available:
        raise ToolError(f"{profile} is not available on this machine "
                        f"(available: {', '.join(available) or 'none'})")
    proc = _run(["busctl", "--system", "--allow-interactive-authorization=no", "set-property",
                 *PPD, "ActiveProfile", "s", profile], 15)
    if proc.returncode != 0:
        raise _failed(proc, f"could not switch to {profile}")
    active = _ppd_property("ActiveProfile")
    log.info("power profile: %s", active)
    return {"active_profile": active, "available": available}


def main() -> None:
    setup_logging("ai-mcp-actions")
    server.run()


if __name__ == "__main__":
    main()
