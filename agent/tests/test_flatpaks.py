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


# Captured from flatpak 1.18.6 (remote-ls --system --updates, C.UTF-8).
REMOTE_LS = ("runtime/org.freedesktop.Platform.codecs-extra/x86_64/25.08-extra\t\tflathub\t14.6 MB\n"
             "app/com.valvesoftware.Steam/x86_64/stable\t1.0.0.85\tflathub\t9.1 MB\n"
             "Warning: something\n")


def test_updates(tmp_path, monkeypatch):
    import datetime as dt
    import subprocess

    from ai_agent import mcp_packages

    ups = flatpaks.parse_updates(REMOTE_LS)
    assert [(u["kind"], u["id"], u["branch"], u["version"]) for u in ups] == [
        ("runtime", "org.freedesktop.Platform.codecs-extra", "25.08-extra", None),
        ("app", "com.valvesoftware.Steam", "stable", "1.0.0.85")]
    assert ups[0]["download_size"] == "14.6 MB"

    ok = flatpaks.check_updates(lambda argv: subprocess.CompletedProcess(argv, 0, REMOTE_LS, ""),
                                have=lambda: True)
    assert len(ok["updates"]) == 2 and "error" not in ok
    bad = flatpaks.check_updates(
        lambda argv: subprocess.CompletedProcess(argv, 1, "", "error: <b>Unable</b> to load summary\n"),
        have=lambda: True)
    assert bad["updates"] == [] and bad["error"] == "error: ?b?Unable?/b? to load summary"

    path = tmp_path / "updates.json"
    assert health.flatpak_updates(path) == []
    flatpaks.save(ok, path)
    now = dt.datetime.fromisoformat(ok["checked"])
    [f] = health.flatpak_updates(path, now)
    assert f["severity"] == "info" and f["title"] == "2 Flatpak updates"
    assert f["detail"].startswith("com.valvesoftware.Steam and 1 runtime.")
    assert health.flatpak_updates(path, now + dt.timedelta(days=5)) == []    # stale

    monkeypatch.setattr(flatpaks, "installed", lambda: True)
    monkeypatch.setattr(flatpaks, "SYSTEM_DIR", tmp_path / "none")
    monkeypatch.setenv("AI_FLATPAK_UPDATES", str(path))
    out = mcp_packages.flatpak_apps()
    assert [u["id"] for u in out["updates"]["waiting"]] == [
        "org.freedesktop.Platform.codecs-extra", "com.valvesoftware.Steam"]
