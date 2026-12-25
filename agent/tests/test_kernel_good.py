"""recipes/desktop-defaults: the copy of the last kernel that worked, and
recipes/wireless-regdb: the wifi country from the time zone."""

import os
import subprocess
import time
from pathlib import Path

import pytest

RECIPES = Path(__file__).resolve().parents[2] / "recipes"
RELEASE = os.uname().release


def stub(folder: Path, name: str, text: str) -> None:
    folder.mkdir(exist_ok=True)
    (folder / name).write_text("#!/bin/sh\n" + text)
    (folder / name).chmod(0o755)


@pytest.fixture
def boot(tmp_path):
    root = tmp_path / "root"
    (root / "boot").mkdir(parents=True)
    (root / "proc").mkdir()
    (root / "boot" / f"vmlinuz-{RELEASE}").write_text("the running kernel")
    (root / "proc/stat").write_text(f"cpu 1 2\nbtime {int(time.time()) + 100}\n")
    return root


def kernel_good(root, session="Class=user\nType=wayland"):
    bin = root.parent / "bin"
    stub(bin, "loginctl", f'''case "$1" in
list-sessions) {"echo '3 1000 me seat0'" if session else ":"} ;;
show-session) printf '%s\\n' '{session}' ;;
esac
''')
    return subprocess.run([RECIPES / "desktop-defaults/files/kernel-good"], text=True,
                          capture_output=True, env={"PATH": f"{bin}:{os.environ['PATH']}",
                                                    "KERNEL_GOOD_ROOT": str(root)})


def test_the_running_kernel_is_kept_when_someone_is_logged_in(boot):
    good = boot / "boot/vmlinuz-good"
    good.write_text("an older kernel")
    p = kernel_good(boot)
    assert p.returncode == 0, p.stderr
    assert good.read_text() == "the running kernel"
    assert sorted(f.name for f in (boot / "boot").iterdir()) == [f"vmlinuz-{RELEASE}", "vmlinuz-good"]
    assert kernel_good(boot).stdout == ""       # the second time there is nothing to do


@pytest.mark.parametrize("session", ["", "Class=greeter\nType=wayland", "Class=user\nType=tty"])
def test_a_kernel_nobody_has_reached_the_desktop_with_is_not_kept(boot, session):
    (boot / "boot/vmlinuz-good").write_text("an older kernel")
    assert kernel_good(boot, session).returncode == 75      # the service tries again
    assert (boot / "boot/vmlinuz-good").read_text() == "an older kernel"


def test_a_kernel_installed_after_the_start_is_not_kept(boot):
    good = boot / "boot/vmlinuz-good"
    good.write_text("an older kernel")
    # The same version built again, a minute after the start
    (boot / "proc/stat").write_text(f"btime {int(time.time()) - 60}\n")
    assert kernel_good(boot).returncode == 0
    assert good.read_text() == "an older kernel"
    # An upgrade: the running kernel's file is gone
    (boot / "boot" / f"vmlinuz-{RELEASE}").unlink()
    assert kernel_good(boot).returncode == 0
    assert good.read_text() == "an older kernel"


@pytest.fixture
def laptop(tmp_path):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    zones = root / "usr/share/zoneinfo"
    zones.mkdir(parents=True)
    (zones / "zone.tab").write_text("# comment\nSE\t+5920+01803\tEurope/Stockholm\n"
                                    "US\t+404251-0740023\tAmerica/New_York\tEastern (most areas)\n")
    return root


def country(root, zone):
    link = root / "etc/localtime"
    link.unlink(missing_ok=True)
    if zone:
        link.symlink_to(zone)
    # The script puts the system's own directories first in PATH, so a
    # stand-in for iw would not be used: only --print is tested here.
    p = subprocess.run([RECIPES / "wireless-regdb/files/setregdomain", "--print"], text=True,
                       capture_output=True, env={**os.environ, "SETREGDOMAIN_ROOT": str(root)})
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def test_the_wifi_country_comes_from_the_time_zone(laptop):
    assert country(laptop, "/usr/share/zoneinfo/Europe/Stockholm") == "SE"
    assert country(laptop, "../usr/share/zoneinfo/America/New_York") == "US"
    assert country(laptop, "/usr/share/zoneinfo/UTC") == ""
    assert country(laptop, None) == ""


def test_a_country_you_have_chosen_wins(laptop):
    own = laptop / "sys/module/cfg80211/parameters/ieee80211_regdom"
    own.parent.mkdir(parents=True)
    own.write_text("NO\n")
    assert country(laptop, "/usr/share/zoneinfo/Europe/Stockholm") == "NO"
    own.write_text("00\n")
    assert country(laptop, "/usr/share/zoneinfo/Europe/Stockholm") == "SE"
