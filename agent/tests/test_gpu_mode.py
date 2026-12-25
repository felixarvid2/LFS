"""recipes/gpu-mode: the graphics modes, against a made-up /sys, /etc and /run."""

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ai_agent import mcp_hardware

FILES = Path(__file__).resolve().parents[2] / "recipes/gpu-mode/files"


def load():
    loader = importlib.machinery.SourceFileLoader("gpu_mode", str(FILES / "gpu-mode"))
    loader_spec = importlib.util.spec_from_loader("gpu_mode", loader)
    module = importlib.util.module_from_spec(loader_spec)
    loader.exec_module(module)
    return module


NV, NV_SOUND, AMD = "0000:01:00.0", "0000:01:00.1", "0000:05:00.0"
PORT = "0000:00:01.1"


class Laptop:
    def __init__(self, root, gm):
        self.root, self.gm = root, gm
        self.write("/etc/hostname", "x")
        self.write("/proc/cmdline", "root=PARTUUID=1 ro quiet")
        self.pci(NV, "0x10de", "0x2d19", "0x030000", "nvidia", {"HDMI-A-1": "disconnected"})
        self.pci(NV_SOUND, "0x10de", "0x22eb", "0x040300", "snd_hda_intel")
        self.pci(AMD, "0x1002", "0x15bf", "0x038000", "amdgpu",
                 {"eDP-1": "connected", "Writeback-1": "unknown"})

    def write(self, path, text):
        p = self.root / path.lstrip("/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n")

    def read(self, path):
        return (self.root / path.lstrip("/")).read_text().strip()

    def pci(self, slot, vendor, device, cls, driver=None, screens=None):
        # The card sits behind its port, as on the real bus.
        bus = self.root / "sys/bus/pci/devices"
        real = self.root / "sys/devices/pci0000:00" / PORT / slot
        real.mkdir(parents=True)
        bus.mkdir(parents=True, exist_ok=True)
        (bus / slot).symlink_to(real)
        base = f"/sys/bus/pci/devices/{slot}"
        for name, value in (("vendor", vendor), ("device", device), ("class", cls)):
            self.write(f"{base}/{name}", value)
        if driver:
            os.symlink(f"../../drivers/{driver}", self.root / base.lstrip("/") / "driver")
        n = int(slot[5:7], 16)
        for name, state in (screens or {}).items():
            self.write(f"{base}/drm/card{n}/card{n}-{name}/status", state)
            (self.root / base.lstrip("/") / f"drm/renderD{128 + n}").mkdir(exist_ok=True)

    def remove(self, slot):
        link = self.root / f"sys/bus/pci/devices/{slot}"
        shutil.rmtree(link.resolve())
        link.unlink()

    def start(self):
        """A restart: /run is empty, and udev meets the card's two parts. The
        ones gpu-mode says yes to are gone."""
        for f in (self.root / "run/gpu-mode").glob("*"):
            f.unlink()
        answers = {s: self.gm.udev(s) for s in (NV, NV_SOUND)
                   if (self.root / f"sys/bus/pci/devices/{s}").exists()}
        for slot, code in answers.items():
            if code == 0:
                self.remove(slot)
        return set(answers.values())


@pytest.fixture
def gm(tmp_path, monkeypatch):
    module = load()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "SCREEN_WAIT", 0.0)
    monkeypatch.setattr(module, "DRIVER_WAIT", 0.0)
    return module


@pytest.fixture
def laptop(tmp_path, gm):
    return Laptop(tmp_path, gm)


def variables(gm, capsys):
    capsys.readouterr()
    assert gm.env(0.0) == 0
    return dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())


def test_hybrid_without_a_file_and_with_mistakes_in_it(gm, laptop, capsys):
    for text in (None, "", "mode = turbo", "mode=", "amd", "# mode = amd", "\x00"):
        if text is not None:
            laptop.write("/etc/gpu-mode.conf", text)
        assert laptop.start() == {1}
        assert gm.running() == "hybrid" and not gm.status()["restart"]
        assert variables(gm, capsys) == {}
    assert gm.parse("mode = amd\n") == gm.parse(" mode=amd # why") == "amd"


def test_a_mode_waits_for_the_restart(gm, laptop, capsys):
    laptop.start()
    s = gm.choose("amd")
    assert (s["running"], s["mode"], s["restart"], s["problem"]) == ("hybrid", "amd", True, None)
    assert "After the next restart: amd" in gm.show(s)
    # An "add" event before the restart does not touch the card.
    assert gm.udev(NV) == 1
    # ... and changing one's mind needs no restart.
    assert gm.choose("hybrid")["restart"] is False
    assert oct(os.stat(laptop.root / "etc/gpu-mode.conf").st_mode & 0o777) == "0o644"


def test_an_add_event_after_install_does_not_remove_a_card_in_use(gm, laptop):
    # gpu-mode was installed while the system ran: nothing in /run yet.
    gm.choose("amd")
    assert gm.udev(NV) == 1 and gm.running() == "hybrid"


def test_amd_removes_every_part_of_the_card(gm, laptop, capsys):
    laptop.start()
    gm.choose("integrated")
    assert laptop.start() == {0}
    s = gm.status()
    assert (s["mode"], s["running"], s["restart"], s["problem"]) == ("amd", "amd", False, None)
    assert s["card"] == {"slot": NV, "id": "0x10de:0x2d19", "driver": None, "render": False, "off": True,
                         "port": PORT, "power": None}
    laptop.write(f"/sys/bus/pci/devices/{PORT}/power_state", "D3cold")
    assert gm.status()["card"]["power"] == "D3cold"
    assert f"{PORT} is in D3cold" in gm.show(gm.status())
    assert variables(gm, capsys) == {}
    # The card is found again although it is not on the bus: both ways back.
    assert s["refused"] == {}
    assert gm.choose("nvidia")["restart"] and gm.choose("hybrid")["restart"]
    # It turns up again (a rescan, a resume): removed again.
    laptop.pci(NV, "0x10de", "0x2d19", "0x030000")
    assert gm.udev(NV) == 0


def test_the_card_with_the_screen_is_never_switched_off(gm, laptop, capsys):
    # The BIOS was set to "dGPU only" after the mode was chosen: AMD is gone.
    laptop.start()
    gm.choose("amd")
    laptop.remove(AMD)
    assert laptop.start() == {1}
    s = gm.status()
    assert s["running"] == "amd" and s["problem"] == "only-card" and not s["card"]["off"]
    assert "not in effect" in gm.show(s)
    with pytest.raises(gm.Refused) as e:
        gm.choose("amd")
    assert e.value.code == "only-card"
    # AMD is there, but the screen is connected to NVIDIA.
    laptop.pci(AMD, "0x1002", "0x15bf", "0x038000", "amdgpu", {"eDP-1": "disconnected"})
    assert laptop.start() == {1}
    assert gm.status()["problem"] == "screen-on-nvidia"


def test_waits_for_the_other_card_to_find_its_screen(gm, laptop, monkeypatch):
    # amdgpu is a module: its connectors come after the PCI devices.
    laptop.write("/etc/gpu-mode.conf", "mode = amd")
    laptop.remove(AMD)
    laptop.pci(AMD, "0x1002", "0x15bf", "0x038000")
    clock = [0.0]
    monkeypatch.setattr(gm, "SCREEN_WAIT", 20.0)
    monkeypatch.setattr(gm.time, "monotonic", lambda: clock[0])

    def sleep(s):
        clock[0] += s
        if 4.0 <= clock[0] < 4.0 + s:
            laptop.write(f"/sys/bus/pci/devices/{AMD}/drm/card5/card5-eDP-1/status", "connected")

    monkeypatch.setattr(gm.time, "sleep", sleep)
    assert gm.udev(NV) == 0 and 4.0 <= clock[0] < 5.0
    # Connectors without a screen: no use in waiting for the full time.
    clock[0] = 100.0
    laptop.write(f"/sys/bus/pci/devices/{AMD}/drm/card5/card5-eDP-1/status", "disconnected")
    assert gm.why_not_off(20.0) == "screen-on-nvidia" and clock[0] < 104.0
    # No connectors at all: the whole time, and then the card stays.
    laptop.remove(AMD)
    laptop.pci(AMD, "0x1002", "0x15bf", "0x038000")
    clock[0] = 200.0
    assert gm.why_not_off(20.0) == "screen-on-nvidia" and clock[0] >= 220.0


def test_nvidia_gives_the_session_its_variables(gm, laptop, capsys):
    laptop.start()
    gm.choose("dedicated")
    assert variables(gm, capsys) == {}              # not before the restart
    assert laptop.start() == {1}
    got = variables(gm, capsys)
    assert got.pop("COSMIC_RENDER_DEVICE") == "0x10de:0x2d19"
    # Exactly what prime-run sets for one program.
    prime = (FILES.parents[1] / "nvidia-utils/files/prime-run").read_text()
    assert got == dict(re.findall(r"^export (\w+)=(\S+)$", prime, re.M))


def test_nvidia_without_the_driver_is_as_hybrid(gm, laptop, capsys):
    laptop.write("/etc/gpu-mode.conf", "mode = nvidia")
    laptop.start()
    (laptop.root / f"sys/bus/pci/devices/{NV}/driver").unlink()
    assert variables(gm, capsys) == {}
    assert gm.status()["problem"] == "no-driver"
    with pytest.raises(gm.Refused) as e:
        gm.choose("nvidia")
    assert e.value.code == "no-driver"


def test_the_way_back_on_the_kernel_command_line(gm, laptop, capsys):
    laptop.write("/etc/gpu-mode.conf", "mode = amd")
    laptop.write("/proc/cmdline", "root=PARTUUID=1 gpu_mode=hybrid ro")
    assert laptop.start() == {1}
    s = gm.status()
    assert (s["running"], s["mode"], s["restart"], s["problem"]) == ("hybrid", "amd", True, None)
    laptop.write("/proc/cmdline", "gpu_mode=nonsense")
    assert laptop.start() == {1} and gm.running() == "hybrid"


def test_a_computer_without_an_nvidia_card(gm, laptop, capsys):
    laptop.remove(NV)
    laptop.remove(NV_SOUND)
    assert laptop.start() == set()
    s = gm.status()
    assert s["card"] is None and s["refused"] == {"amd": "no-card", "nvidia": "no-card"}
    assert gm.main(["set", "amd", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "no-card"
    assert gm.main(["set", "turbo"]) == 1
    assert "no such mode" in capsys.readouterr().err


def test_strange_slots_are_left_alone(gm, laptop):
    laptop.write("/etc/gpu-mode.conf", "mode = amd")
    for slot in ("", "../../x", "0000:01:00.0/..", "0000:01:00.8"):
        assert gm.udev(slot) == 2


def test_json_for_the_panel(gm, laptop, capsys):
    laptop.start()
    assert gm.main(["set", "nvidia", "--json"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["mode"] == "nvidia" and s["restart"]
    assert gm.main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == s
    assert gm.main([]) == 0
    assert capsys.readouterr().out.startswith("Mode: hybrid")


def test_the_generator_is_silent_outside_the_mode():
    # /run/gpu-mode does not exist here.
    r = subprocess.run([FILES / "60-gpu-mode"], capture_output=True, text=True)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_the_rule_and_the_policy():
    rule = next(line for line in (FILES / "50-gpu-mode.rules").read_text().splitlines()
                if line and not line.startswith("#"))
    # Before the driver is loaded (80-drivers.rules), and only on "add".
    assert rule.startswith('ACTION=="add"') and rule.index("PROGRAM==") < rule.index("ATTR{remove}")
    # udev refuses to set MODALIAS and then skips the whole line: the driver is
    # taken away afterwards instead.
    assert "ENV{MODALIAS}" not in rule and 'ENV{GPU_MODE_OFF}="1"' in rule
    late = (FILES / "81-gpu-mode.rules").read_text().splitlines()[-1]
    assert 'ENV{GPU_MODE_OFF}=="1"' in late and late.endswith('RUN:="/usr/bin/true"')
    action = ET.parse(FILES / "lfs.gpu-mode.policy").getroot().find("action")
    notes = {a.get("key").rsplit(".", 1)[-1]: a.text for a in action.findall("annotate")}
    assert notes == {"path": "/usr/bin/gpu-mode", "argv1": "set"}
    assert action.find("defaults/allow_active").text == "auth_admin_keep"
    assert action.find("defaults/allow_any").text == "no"


def test_the_agent_sees_the_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_hardware, "GPU_MODE", tmp_path / "boot")
    assert mcp_hardware.graphics_mode() == "hybrid"
    (tmp_path / "boot").write_text("amd\n")
    assert mcp_hardware.graphics_mode() == "amd"
