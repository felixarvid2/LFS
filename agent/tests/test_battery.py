"""Charge limits: Lenovo's charge_types and conservation_mode, and the
thresholds of other laptops, against a fake /sys."""

import pytest

from ai_agent import battery as bat


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def power_supply(sys_dir, name, kind, **attrs):
    d = sys_dir / "class/power_supply" / name
    write(d / "type", kind)
    for key, value in attrs.items():
        write(d / key, value)
    return d


@pytest.fixture
def legion(tmp_path):
    """Linux 6.17 and later on the Legion: charge_types on BAT0."""
    s = tmp_path / "sys"
    power_supply(s, "ADP0", "Mains", online="1")
    power_supply(s, "BAT0", "Battery", charge_types="Fast [Standard] Long_Life")
    return s


def test_parse_charge_types():
    assert bat.parse_charge_types("Fast [Standard] Long_Life") == (
        "standard", ["fast", "standard", "long-life"])
    assert bat.parse_charge_types("[Long_Life] Standard") == ("long-life", ["long-life", "standard"])
    assert bat.parse_charge_types("Trickle [Adaptive]") == ("adaptive", ["trickle", "adaptive"])
    assert bat.parse_charge_types(None) == (None, [])


def test_batteries_with_charge_types(legion):
    assert bat.batteries(legion) == [{
        "name": "BAT0", "mode": "standard", "modes": ["fast", "standard", "long-life"],
        "mode_via": "charge_types", "limit_percent": None, "start_percent": None}]


def test_older_kernel_uses_conservation_mode(tmp_path):
    s = tmp_path / "sys"
    power_supply(s, "BAT0", "Battery")
    write(s / "bus/platform/drivers/ideapad_acpi/VPC2004:00/conservation_mode", "1")
    b = bat.batteries(s)[0]
    assert (b["mode"], b["modes"], b["mode_via"]) == ("long-life", ["standard", "long-life"],
                                                       "conservation_mode")
    bat.apply({"mode": "standard"}, s)
    assert (s / "bus/platform/drivers/ideapad_acpi/VPC2004:00/conservation_mode").read_text() == "0"


def test_apply_writes_the_kernel_name(legion):
    assert bat.apply({"mode": "long-life"}, legion) == ["BAT0: charge type Long_Life"]
    assert (legion / "class/power_supply/BAT0/charge_types").read_text() == "Long_Life"


def test_apply_a_limit_keeps_start_below_end(tmp_path):
    s = tmp_path / "sys"
    d = power_supply(s, "BAT0", "Battery", charge_control_end_threshold="100",
                     charge_control_start_threshold="90")
    assert bat.apply({"limit": 80}, s) == ["BAT0: charging stops at 80 %"]
    assert (d / "charge_control_end_threshold").read_text() == "80"
    assert (d / "charge_control_start_threshold").read_text() == "75"
    b = bat.batteries(s)[0]
    assert (b["mode"], b["limit_percent"], b["start_percent"]) == (None, 80, 75)


def test_apply_what_the_laptop_cannot_do_fails(legion):
    with pytest.raises(bat.ConfigError, match=r"limit = 80 \(done: BAT0: charge type Long_Life\)"):
        bat.apply({"mode": "long-life", "limit": 80}, legion)
    with pytest.raises(bat.ConfigError, match="mode = fast"):
        bat.apply({"mode": "fast"}, legion.parent / "nothing")


@pytest.mark.parametrize("text, expected", [
    ("mode = long-life\n", {"mode": "long-life"}),
    ("# Lenovo\nmode=standard  # off\n\nlimit = 80\n", {"mode": "standard", "limit": 80}),
    ("", {}),
])
def test_parse_config(text, expected):
    assert bat.parse_config(text) == expected


@pytest.mark.parametrize("text, error", [
    ("mode = longlife", "mode must be one of"),
    ("limit = 20", "limit must be a percentage"),
    ("limit = 80%", "expected key = value"),
    ("limt = 80", "unknown setting 'limt'"),
    ("mode long-life", "expected key = value"),
])
def test_config_typos_are_errors(text, error):
    with pytest.raises(bat.ConfigError, match=error):
        bat.parse_config(text)


def test_main_apply(legion, tmp_path, monkeypatch, capsys):
    conf = tmp_path / "battery-charge.conf"
    monkeypatch.setattr(bat, "SYS", legion)
    monkeypatch.setattr(bat, "CONFIG", conf)
    assert bat.main(["apply"]) == 0
    assert "does not exist" in capsys.readouterr().out
    conf.write_text("mode = long-life\n")
    assert bat.main(["apply"]) == 0
    assert (legion / "class/power_supply/BAT0/charge_types").read_text() == "Long_Life"
    conf.write_text("mode = turbo\n")
    assert bat.main(["apply"]) == 2                 # a mistake in the file: no retry
    assert "mode must be one of" in capsys.readouterr().err
    st = bat.status()
    assert st["config"] is None and "mode must be one of" in st["config_error"]
    conf.write_bytes(b"mode = long-life \xe4\n")    # Latin-1, not UTF-8
    assert bat.main(["apply"]) == 2
    assert "not UTF-8" in bat.status()["config_error"]
    conf.write_text("mode = fast\n")
    (legion / "class/power_supply/BAT0/charge_types").unlink()   # not there (yet): retry
    assert bat.main(["apply"]) == 1
    assert "does not support" in capsys.readouterr().err
