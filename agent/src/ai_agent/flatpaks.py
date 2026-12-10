"""Flatpak programs installed for the whole system, read from /var/lib/flatpak.

Read straight from the installation directory, without the flatpak command
(which may want the network or a D-Bus session): each installed ref is
<dir>/{app,runtime}/<id>/<arch>/<branch>/active. Installations in a user's
home are not visible from the agent's sandbox (ProtectHome=).

The NVIDIA userspace inside the sandbox comes from Flathub as the runtime
org.freedesktop.Platform.GL.nvidia-<driver version>, and has to match the
loaded kernel driver exactly. After the driver is upgraded (lpkg upgrade
nvidia-open nvidia-utils), `flatpak update` installs the new one; until
then Flatpak programs cannot use the NVIDIA card.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

SYSTEM_DIR = Path(os.environ.get("AI_FLATPAK_DIR", "/var/lib/flatpak"))
NVIDIA_VERSION = Path("/sys/module/nvidia/version")
ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def installed() -> bool:
    return shutil.which("flatpak") is not None


def refs(kind: str, base: Path | None = None) -> list[dict]:
    """Installed apps or runtimes: id, arch, branch."""
    root = (base or SYSTEM_DIR) / kind
    out = []
    for ident in sorted(root.iterdir()) if root.is_dir() else []:
        if not ID_RE.match(ident.name):
            continue
        for arch in sorted(ident.iterdir()) if ident.is_dir() else []:
            for branch in sorted(arch.iterdir()) if arch.is_dir() else []:
                if (branch / "active").exists():
                    out.append({"id": ident.name, "arch": arch.name, "branch": branch.name})
    return out


def nvidia_driver(path: Path = NVIDIA_VERSION) -> str | None:
    try:
        return path.read_text().strip() or None
    except OSError:
        return None


def gl_extension(driver: str, bits: int = 64) -> str:
    """org.freedesktop.Platform.GL.nvidia-620-73-04 for driver 620.73.04
    (GL32 for 32-bit programs such as Steam's)."""
    return f"org.freedesktop.Platform.GL{'32' if bits == 32 else ''}.nvidia-" + \
        driver.replace(".", "-")


def status(base: Path | None = None, driver_path: Path = NVIDIA_VERSION,
           have=installed) -> dict:
    if not have():
        return {"installed": False}
    apps, runtimes = refs("app", base), refs("runtime", base)
    out = {"installed": True, "apps": apps,
           "runtimes": [r for r in runtimes if ".GL." not in r["id"] and ".GL32." not in r["id"]],
           "nvidia_driver": nvidia_driver(driver_path)}
    driver = out["nvidia_driver"]
    if driver:
        ids = {r["id"] for r in runtimes}
        want = gl_extension(driver)
        out["nvidia_gl"] = {"extension": want, "installed": want in ids,
                            "32bit_installed": gl_extension(driver, 32) in ids,
                            "others_installed": sorted(i for i in ids if ".nvidia-" in i
                                                       and i not in (want, gl_extension(driver, 32)))}
    return out
