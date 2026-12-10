"""The network MCP server with canned `nmcli --terse` output."""

import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from ai_agent import mcp_network as mn


@pytest.fixture
def nmcli(monkeypatch):
    calls, outputs = [], {}

    def run(argv):
        calls.append(argv)
        joined = " ".join(argv)
        for key, out in outputs.items():
            if key in joined:
                return out
        return ""

    monkeypatch.setattr(mn, "_run", run)
    return calls, outputs


def test_tools_are_registered_read_only():
    tools = asyncio.run(mn.server.list_tools())
    assert {t.name for t in tools} == {"network_status", "device_details", "connections",
                                       "connection_details", "wifi_networks", "firewall"}
    assert all(t.annotations.read_only_hint for t in tools)


def test_split_terse_unescapes():
    assert mn.split_terse(r"*:Café\: 5G:72:WPA2") == ["*", "Café: 5G", "72", "WPA2"]
    assert mn.split_terse(r"a\\b::c") == ["a\\b", "", "c"]


def test_network_status(nmcli):
    calls, outputs = nmcli
    outputs["general status"] = "running:connected:full:enabled:enabled:enabled\n"
    outputs["device status"] = ("wlp3s0:wifi:connected:Hemma\n"
                                "enp4s0:ethernet:unavailable:\n"
                                "lo:loopback:connected (externally):lo\n")
    status = mn.network_status()
    assert status["general"]["connectivity"] == "full"
    assert status["devices"][0] == {"device": "wlp3s0", "type": "wifi",
                                    "state": "connected", "connection": "Hemma"}
    assert all(c[:3] == ["nmcli", "--terse", "--colors"] for c in calls)


def test_device_details_drops_mac_and_validates(nmcli):
    calls, outputs = nmcli
    outputs["device show"] = ("GENERAL.DEVICE:wlp3s0\nGENERAL.HWADDR:AA:BB:CC:DD:EE:FF\n"
                              "GENERAL.DRIVER:rtw89_8852be\nIP4.ADDRESS[1]:192.168.1.20/24\n"
                              "IP4.DNS[1]:192.168.1.1\nIP6.ADDRESS[1]:fe80::1/64\n"
                              "IP4.DOMAIN[1]:--\nIP6.GATEWAY:fe80\\:\\:2\n")
    d = mn.device_details("wlp3s0")
    assert d["GENERAL.DRIVER"] == "rtw89_8852be"
    assert d["IP6.ADDRESS[1]"] == "fe80::1/64"
    assert d["IP6.GATEWAY"] == "fe80::2"            # escaped form
    assert "GENERAL.HWADDR" not in d and "IP4.DOMAIN[1]" not in d
    for bad in ["wl p3s0", "-h", "a" * 16, "../x"]:
        with pytest.raises(ToolError):
            mn.device_details(bad)


def test_connection_details_never_shows_secrets(nmcli):
    calls, outputs = nmcli
    outputs["connection show id"] = (
        "connection.id:Hemma\nconnection.autoconnect:yes\nipv4.method:auto\n"
        "ipv4.dns:1.1.1.1\n802-11-wireless.ssid:Hemma\n"
        "802-11-wireless.seen-bssids:AA:BB:CC:DD:EE:FF\n"
        "802-11-wireless.mac-address:AA:BB:CC:DD:EE:01\n"
        "802-11-wireless-security.key-mgmt:wpa-psk\n"
        "802-11-wireless-security.psk:hunter22\n"
        "802-1x.password:secret1\nvpn.secrets:x\n"
        "connection.permissions:password=hunter3\n")
    d = mn.connection_details("Hemma")
    assert d["802-11-wireless-security.key-mgmt"] == "wpa-psk"
    assert d["ipv4.dns"] == "1.1.1.1"
    flat = repr(d)
    for secret in ("hunter22", "secret1", "AA:BB", "hunter3"):
        assert secret not in flat
    assert calls[-1][-3:] == ["show", "id", "Hemma"]
    assert "--show-secrets" not in calls[-1] and "-s" not in calls[-1]


def test_wifi_hides_neighbour_names(nmcli):
    calls, outputs = nmcli
    outputs["wifi list"] = (" :Granne:40:WPA2:6:130 Mbit/s\n"
                            "*:Hemma:72:WPA2:36:866 Mbit/s\n"
                            " :Annan\\: 5G:81:WPA3:44:1200 Mbit/s\n")
    w = mn.wifi_networks()
    assert w["connected"] == {"ssid": "Hemma", "signal": "72", "security": "WPA2",
                              "chan": "36", "rate": "866 Mbit/s"}
    assert [o["signal"] for o in w["others"]] == ["81", "40"]
    assert "Granne" not in repr(w) and "Annan" not in repr(w)
    assert "--rescan" in calls[-1] and "no" in calls[-1]


def test_nmcli_missing(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(mn.subprocess, "run", boom)
    with pytest.raises(ToolError, match="NetworkManager"):
        mn.network_status()


def test_mac_inside_a_value_is_masked():
    """Seen on the laptop: the DHCP client identifier is "01:" + the MAC."""
    text = ("DHCP4.OPTION[2]:dhcp_client_identifier = 01\\:14\\:b5\\:cd\\:63\\:86\\:05\n"
            "IP6.ADDRESS[1]:fe80\\:\\:3d34\\:7636\\:f49f\\:cc8f/64\n"
            "IP6.GATEWAY:fe80\\:\\:ba66\\:85ff\\:fe1b\\:d79f\n"
            "IP4.ADDRESS[1]:192.168.0.204/24\n")
    out = mn._key_values(text, ("DHCP4.", "IP6.", "IP4."))
    assert out["DHCP4.OPTION[2]"] == "dhcp_client_identifier = [MAC]"
    assert out["IP6.ADDRESS[1]"] == "fe80::3d34:7636:f49f:cc8f/64"
    assert out["IP6.GATEWAY"] == "fe80::ba66:85ff:fe1b:d79f"
    assert out["IP4.ADDRESS[1]"] == "192.168.0.204/24"
