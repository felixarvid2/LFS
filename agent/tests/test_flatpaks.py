"""Flatpak as the agent sees it: refs read from the installation directory,
and the NVIDIA userspace that has to match the loaded driver."""

from ai_agent import flatpaks, health


def ref(base, kind, ident, branch, arch="x86_64"):
    d = base / kind / ident / arch / branch
    (d / "0123abcd").mkdir(parents=True)
    (d / "active").symlink_to("0123abcd")


def test_status(tmp_path):
    base = tmp_path / "flatpak"
    ref(base, "app", "com.valvesoftware.Steam", "stable")
    ref(base, "runtime", "org.freedesktop.Platform", "25.08")
    ref(base, "runtime", "org.freedesktop.Platform.GL.nvidia-620-70-10", "1.4")
    ref(base, "runtime", "org.freedesktop.Platform.GL32.nvidia-620-73-04", "1.4", "i386")
    (base / "app/broken/x86_64/stable").mkdir(parents=True)     # no active: half-removed
    driver = tmp_path / "version"
    driver.write_text("620.73.04\n")

    assert flatpaks.status(base, driver, have=lambda: False) == {"installed": False}
    st = flatpaks.status(base, driver, have=lambda: True)
    assert [a["id"] for a in st["apps"]] == ["com.valvesoftware.Steam"]
    assert [r["id"] for r in st["runtimes"]] == ["org.freedesktop.Platform"]
    assert st["nvidia_gl"] == {
        "extension": "org.freedesktop.Platform.GL.nvidia-620-73-04", "installed": False,
        "32bit_installed": True,
        "others_installed": ["org.freedesktop.Platform.GL.nvidia-620-70-10"]}

    [f] = health.flatpak(lambda: st)
    assert (f["id"], f["severity"]) == ("flatpak:nvidia-gl:620.73.04", "warning")
    assert "flatpak update" in f["detail"]

    ref(base, "runtime", "org.freedesktop.Platform.GL.nvidia-620-73-04", "1.4")
    assert health.flatpak(lambda: flatpaks.status(base, driver, have=lambda: True)) == []
    # no NVIDIA driver loaded, or no programs: nothing to say
    assert "nvidia_gl" not in flatpaks.status(base, tmp_path / "none", have=lambda: True)
    assert health.flatpak(lambda: {"installed": True, "apps": [], "nvidia_gl": {"installed": False}}) == []
    assert health.flatpak(lambda: {"installed": False}) == []
