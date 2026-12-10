"""The firewall as the agent sees it: listening ports, rule files, openings."""

import subprocess
from pathlib import Path

from ai_agent import firewall, health, mcp_network

RECIPE = Path(__file__).parents[2] / "recipes/nftables"
HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid\n"


def proc_net(tmp_path):
    d = tmp_path / "net"
    d.mkdir()
    (d / "tcp").write_text(HEADER +
        "   0: 0100007F:0277 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0\n"   # cups 127.0.0.1:631
        "   1: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0\n"   # sshd 0.0.0.0:22
        "   2: 0132A8C0:0016 0232A8C0:D431 01 00000000:00000000 00:00000000 00000000 0\n")  # a connection
    (d / "tcp6").write_text(HEADER +
        "   0: 00000000000000000000000000000000:0016 00000000000000000000000000000000:0000 0A 0\n"  # [::]:22
        "   1: 00000000000000000000000001000000:1F90 00000000000000000000000000000000:0000 0A 0\n"  # [::1]:8080
        "   2: 0000000000000000FFFF00000100007F:1F91 00000000000000000000000000000000:0000 0A 0\n")  # ::ffff:127.0.0.1:8081
    (d / "udp").write_text(HEADER +
        "   0: 00000000:14E9 00000000:0000 07 00000000:00000000 00:00000000 00000000 0\n"   # 0.0.0.0:5353
        "   1: 0132A8C0:A1B2 08080808:0035 01 00000000:00000000 00:00000000 00000000 0\n")  # a DNS query
    return d


def test_listening(tmp_path):
    got = [(e["proto"], e["address"], e["port"], e["local_only"])
           for e in firewall.listening(proc_net(tmp_path))]
    assert got == [("tcp", "0.0.0.0", 22, False), ("tcp", "::", 22, False),
                   ("tcp", "127.0.0.1", 631, True), ("udp", "0.0.0.0", 5353, False),
                   ("tcp", "::1", 8080, True), ("tcp", "127.0.0.1", 8081, True)]
    assert firewall.listening(tmp_path / "missing") == []


def test_rule_files_openings_and_reachability(tmp_path):
    conf = tmp_path / "nftables.conf"
    conf.write_text((RECIPE / "nftables.conf").read_text())
    d = tmp_path / "nftables.d"
    d.mkdir()
    (d / "ssh.nft").write_text((RECIPE / "examples/ssh.nft").read_text())
    (d / "web.nft").write_text("# tcp dport 9999 accept (a comment)\n"
                               "tcp dport { 80, 443, 8000-8010 } accept\n"
                               "udp dport 5353 counter drop\n")
    files = firewall.rule_files(conf, d)
    assert list(files) == [str(conf), str(d / "ssh.nft"), str(d / "web.nft")]
    opened = firewall.openings(files, conf)
    assert [(o["proto"], o["ports"]) for o in opened] == [
        ("tcp", [(22, 22)]), ("tcp", [(80, 80), (443, 443), (8000, 8010)])]
    assert firewall.is_open("tcp", 8005, opened) and not firewall.is_open("udp", 22, opened)

    listeners = firewall.listening(proc_net(tmp_path))
    reach = {(e["proto"], e["address"], e["port"]): e["reachable_from"]
             for e in firewall.reachability(listeners, opened, active=True)}
    assert reach[("tcp", "0.0.0.0", 22)] == "the network (opened in /etc/nftables.d)"
    assert reach[("udp", "0.0.0.0", 5353)] == "blocked by the firewall"
    assert reach[("tcp", "127.0.0.1", 631)] == "this computer only"
    off = firewall.reachability(listeners, [], active=False)
    assert off[3]["reachable_from"] == "the network (the firewall is not active)"


def test_the_default_ruleset_opens_nothing(tmp_path):
    files = {str(firewall.CONF): (RECIPE / "nftables.conf").read_text()}
    assert firewall.openings(files) == []
    text = (RECIPE / "nftables.conf").read_text()
    assert "policy drop" in text and 'include "/etc/nftables.d/*.nft"' in text
    assert text.splitlines()[0] == "#!/usr/sbin/nft -f"
    assert "flush ruleset" in text      # a reload replaces everything at once


def proc(stdout):
    return subprocess.CompletedProcess([], 0, stdout, "")


def test_health_firewall():
    assert health.firewall(lambda argv: proc("inactive\n"), installed=lambda: False) == []
    [f] = health.firewall(lambda argv: proc("inactive\n"), installed=lambda: True)
    assert (f["id"], f["severity"]) == ("firewall:off", "warning")
    assert health.firewall(lambda argv: proc("active\n"), installed=lambda: True) == []
    # failed: the fallback is loaded, and failed_units reports the unit
    assert health.firewall(lambda argv: proc("failed\n"), installed=lambda: True) == []


def test_mcp_firewall(tmp_path, monkeypatch):
    conf = tmp_path / "nftables.conf"
    conf.write_text("flush ruleset\n# token=abc123secret\n")
    d = tmp_path / "nftables.d"
    d.mkdir()
    (d / "ssh.nft").write_text("tcp dport 22 accept\n")
    net = proc_net(tmp_path)
    monkeypatch.setattr(firewall, "CONF", conf)
    monkeypatch.setattr(firewall, "DROPINS", d)
    monkeypatch.setattr(firewall, "PROC_NET", net)
    monkeypatch.setattr(mcp_network, "firewall_state", lambda: "inactive")
    out = mcp_network.firewall()
    assert out["service"] == "inactive" and "off" in out["note"]
    assert "abc123secret" not in out["files"][str(conf)]
    assert [o["ports"] for o in out["openings"]] == [[(22, 22)]]
    assert {e["reachable_from"] for e in out["listening"] if not e["local_only"]} == {
        "the network (the firewall is not active)"}

    monkeypatch.setattr(mcp_network, "firewall_state", lambda: "active")
    ssh = [e for e in mcp_network.firewall()["listening"]
           if e["port"] == 22 and not e["local_only"]]
    assert ssh and {e["reachable_from"] for e in ssh} == {"the network (opened in /etc/nftables.d)"}
    # failed: the closed fallback is loaded, so the opening in the files does not count
    monkeypatch.setattr(mcp_network, "firewall_state", lambda: "failed")
    out = mcp_network.firewall()
    assert {e["reachable_from"] for e in out["listening"] if not e["local_only"]} == {
        "blocked by the firewall"}
