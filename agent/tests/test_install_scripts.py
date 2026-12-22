"""install-agent.sh and uninstall-agent.sh stay in step: whatever the first
puts in the system, the second removes."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SYSTEM = Path(__file__).resolve().parents[2] / "system"
INSTALL = (SYSTEM / "install-agent.sh").read_text()
UNINSTALL = (SYSTEM / "uninstall-agent.sh").read_text()

# Paths install-agent.sh names but does not create, or that are the user's
# settings and keys and go only with --purge (checked separately).
NOT_INSTALLED = {"/usr/bin/bash", "/usr/sbin/smartctl", "/etc/battery-charge.conf"}


def _installed() -> set[str]:
    paths = set(re.findall(r'(?:/usr|/etc)/[A-Za-z0-9_./@$-]+', INSTALL))
    loop = re.search(r'for u in ([^;]+); do', INSTALL)
    assert loop, "the loop over the backup units moved"
    if "/usr/lib/systemd/system/$u" in paths:
        paths.discard("/usr/lib/systemd/system/$u")
        paths |= {f"/usr/lib/systemd/system/{u}" for u in loop.group(1).replace("\\", " ").split()}
    return {p for p in paths if p not in NOT_INSTALLED and not p.startswith("/etc/ai")}


def test_every_installed_path_is_removed():
    missing = sorted(p for p in _installed()
                     if p not in UNINSTALL
                     and not any(p.startswith(d + "/") for d in
                                 ("/usr/share/ai", "/usr/lib/pop-launcher/plugins/ai")))
    assert not missing, f"uninstall-agent.sh leaves these behind: {missing}"


def test_every_enabled_unit_is_disabled():
    enabled = set()
    for block in re.findall(r'systemctl enable(?: --now)?((?:[^\n]*\\\n)*[^\n]*)', INSTALL):
        enabled |= {w for w in block.replace("\\", " ").split() if "." in w}
    enabled |= set(re.search(r'snap_units="([^"]+)"', INSTALL).group(1).split())
    assert enabled, "found no systemctl enable in install-agent.sh"
    missing = sorted(u for u in enabled if u not in UNINSTALL)
    assert not missing, f"uninstall-agent.sh does not disable: {missing}"


def test_purge_removes_settings_state_and_users():
    purge = UNINSTALL.split('if [ "$purge" = yes ]; then', 1)[1].split("else", 1)[0]
    for p in ("/etc/ai", "/var/lib/ai ", "/var/lib/ai-changes", "/var/lib/ai-backup",
              "/var/lib/ai-llm", "/usr/lib/sysusers.d/ai.conf"):
        assert p in purge, p
    units = (SYSTEM / "systemd").glob("*.service")
    dirs = set()
    for u in units:
        for kind, where in (("StateDirectory", "/var/lib/"), ("CacheDirectory", "/var/cache/")):
            dirs |= {where + d for d in re.findall(rf'^{kind}=(\S+)', u.read_text(), re.M)}
    missing = sorted(d for d in dirs if not re.search(re.escape(d) + r'(\s|$)', purge))
    assert not missing, f"--purge leaves: {missing}"
    users = set(re.findall(r'^u (\S+)', (SYSTEM / "sysusers.d/ai.conf").read_text(), re.M))
    groups = set(re.findall(r'^g (\S+)', (SYSTEM / "sysusers.d/ai.conf").read_text(), re.M))
    assert users and all(u in purge for u in users)
    assert groups and all(g in purge for g in groups)


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck is not installed")
def test_shellcheck():
    subprocess.run(["shellcheck", str(SYSTEM / "uninstall-agent.sh")], check=True)
