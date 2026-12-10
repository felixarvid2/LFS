"""Run every read-only tool of the packages, network and hardware MCP servers
once, on this machine, and print what the agent would see. Nothing leaves the
machine and nothing is changed. Run as your normal user (not root) from the
repo, with a venv that has the agent installed:

    python3 -m venv /tmp/aivenv && /tmp/aivenv/bin/pip install ./agent
    /tmp/aivenv/bin/python tools/provning/prova-mcp.py > tools/provning/resultat-mcp.txt

Read the output before you push it: it contains your device list, your own
wifi network's name and the machine's IP addresses.
"""
import json
import os
import sys
import traceback

os.environ.setdefault("AI_AGENT_CONFIG", "/nonexistent")  # built-in privacy rules

from ai_agent import mcp_hardware, mcp_network, mcp_packages  # noqa: E402

CALLS = [
    (mcp_hardware, "pci_devices", {}), (mcp_hardware, "pci_devices", {"only_without_driver": True}),
    (mcp_hardware, "gpus", {}), (mcp_hardware, "usb_devices", {}),
    (mcp_hardware, "temperatures", {}), (mcp_hardware, "battery", {}),
    (mcp_hardware, "radios", {}), (mcp_hardware, "power", {}),
    (mcp_hardware, "memory_and_disk", {}),
    (mcp_network, "network_status", {}), (mcp_network, "connections", {}),
    (mcp_network, "wifi_networks", {}),
    (mcp_packages, "list_packages", {}), (mcp_packages, "needs_rebuild", {}),
]


def main() -> int:
    calls = list(CALLS)
    try:  # details of the first connected device and the active connection
        status = mcp_network.network_status()
        dev = next((d for d in status["devices"] if d["state"] == "connected"
                    and d["type"] in ("wifi", "ethernet")), None)
        if dev:
            calls += [(mcp_network, "device_details", {"device": dev["device"]}),
                      (mcp_network, "connection_details", {"name": dev["connection"]})]
    except Exception:
        pass
    for mod, name, args in calls:
        print(f"== {mod.__name__.rsplit('.', 1)[-1]}.{name}({json.dumps(args) if args else ''})")
        try:
            print(json.dumps(getattr(mod, name)(**args), indent=1, ensure_ascii=False))
        except Exception as exc:  # ToolError and friends: show, keep going
            print(f"ERROR: {type(exc).__name__}: {exc}")
            if os.environ.get("TRACE"):
                traceback.print_exc()
    return 0


if __name__ == "__main__":
    sys.exit(main())
