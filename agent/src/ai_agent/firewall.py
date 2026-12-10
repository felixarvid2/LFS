"""The firewall as the agent sees it, without privileges.

Reading the loaded ruleset (`nft list ruleset`) takes CAP_NET_ADMIN, which
the agent does not have. What it can read is enough for a diagnosis:

- whether nftables.service is active (it loads /etc/nftables.conf at boot,
  or the closed fallback ruleset when that file is broken, and then fails),
- the rule files /etc/nftables.conf and /etc/nftables.d/*.nft, where the
  openings are (one file per service, e.g. "tcp dport 22 accept"),
- which ports something listens on, from /proc/net (without the program:
  that is only visible to root).

Together: "sshd listens on 22, but no file opens 22, so the firewall blocks
it". Changing the firewall is the user's: the files are protected from the
changes server, and the agent may not restart nftables.service.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path

from .redact import redact

CONF = Path("/etc/nftables.conf")
DROPINS = Path("/etc/nftables.d")
NFT = Path("/usr/sbin/nft")
PROC_NET = Path("/proc/net")
MAX_FILE = 20_000

TCP_LISTEN, UDP_UNCONNECTED = "0A", "07"
PORT_RE = re.compile(r"\b(tcp|udp)\s+dport\s+(\{[^}]*\}|[0-9]+(?:-[0-9]+)?)")


def installed(conf: Path | None = None, nft: Path | None = None) -> bool:
    return (nft or NFT).exists() or (conf or CONF).exists()


def _address(hexaddr: str) -> str:
    """/proc/net/tcp writes addresses as 32-bit words in host (little-endian) order."""
    raw = bytes.fromhex(hexaddr)
    words = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    return str(ipaddress.ip_address(words))


def listening(proc_net: Path | None = None) -> list[dict]:
    """TCP sockets in LISTEN and bound, unconnected UDP sockets."""
    proc_net = proc_net or PROC_NET
    found = {}
    for proto, family in (("tcp", "tcp"), ("tcp", "tcp6"), ("udp", "udp"), ("udp", "udp6")):
        try:
            lines = (proc_net / family).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 4:
                continue
            local, remote, state = fields[1], fields[2], fields[3]
            wanted = TCP_LISTEN if proto == "tcp" else UDP_UNCONNECTED
            if state != wanted or (proto == "udp" and not remote.endswith(":0000")):
                continue
            hexaddr, hexport = local.split(":")
            try:
                addr = ipaddress.ip_address(_address(hexaddr))
            except ValueError:
                continue
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
                addr = addr.ipv4_mapped
            port = int(hexport, 16)
            key = (proto, str(addr), port)
            found[key] = {"proto": proto, "address": str(addr), "port": port,
                          "local_only": addr.is_loopback}
    return sorted(found.values(), key=lambda e: (e["port"], e["proto"], e["address"]))


def rule_files(conf: Path | None = None, dropins: Path | None = None) -> dict[str, str]:
    conf, dropins = conf or CONF, dropins or DROPINS
    files = [conf] + (sorted(dropins.glob("*.nft")) if dropins.is_dir() else [])
    out = {}
    for f in files:
        try:
            out[str(f)] = redact(f.read_text(errors="replace")[:MAX_FILE])
        except OSError as exc:
            out[str(f)] = f"(cannot read: {exc.strerror})"
    return out


def _ports(spec: str) -> list[tuple[int, int]]:
    out = []
    for part in spec.strip("{} ").split(","):
        part = part.strip()
        m = re.fullmatch(r"([0-9]+)(?:-([0-9]+))?", part)
        if m:
            out.append((int(m.group(1)), int(m.group(2) or m.group(1))))
    return out


def openings(files: dict[str, str], conf: Path | None = None) -> list[dict]:
    """The "tcp dport …" and "udp dport …" rules in the drop-in files (not in
    nftables.conf, whose only one is the DHCPv6 answer). An opening may be
    limited to some addresses: the rule is given as it is written."""
    out = []
    for path, text in files.items():
        if path == str(conf or CONF):
            continue
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            for proto, spec in PORT_RE.findall(line):
                if "accept" in line:
                    out.append({"file": path, "proto": proto, "ports": _ports(spec),
                                "rule": line})
    return out


def is_open(proto: str, port: int, opened: list[dict]) -> bool:
    return any(o["proto"] == proto and lo <= port <= hi
               for o in opened for lo, hi in o["ports"])


def reachability(listeners: list[dict], opened: list[dict], active: bool) -> list[dict]:
    """Each listener with what can reach it: only this computer, the network
    through an opening, the network because the firewall is off, or nothing
    from outside (blocked)."""
    out = []
    for e in listeners:
        if e["local_only"]:
            reach = "this computer only"
        elif not active:
            reach = "the network (the firewall is not active)"
        elif is_open(e["proto"], e["port"], opened):
            reach = "the network (opened in /etc/nftables.d)"
        else:
            reach = "blocked by the firewall"
        out.append(e | {"reachable_from": reach})
    return out
