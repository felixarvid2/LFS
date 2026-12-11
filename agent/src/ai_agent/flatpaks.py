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

Updates: ai-flatpak-updates.timer runs `ai-flatpak-updates --save` daily as
the user ai, with network, and writes /var/cache/ai-flatpak/updates.json.
`flatpak remote-ls --updates` needs no root for the system installation.
The health check and the agent read that file: they have no network.

    ai-flatpak-updates [--json] [--save]
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SYSTEM_DIR = Path(os.environ.get("AI_FLATPAK_DIR", "/var/lib/flatpak"))
NVIDIA_VERSION = Path("/sys/module/nvidia/version")
ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
REF_RE = re.compile(r"^(app|runtime)/[A-Za-z0-9_.-]+/[A-Za-z0-9_]+/[A-Za-z0-9_.-]+$")
UPDATES = Path(os.environ.get("AI_FLATPAK_UPDATES", "/var/cache/ai-flatpak/updates.json"))
TIMEOUT = 300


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
           have=None) -> dict:
    if not (have or installed)():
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


# -- updates -----------------------------------------------------------------

def _run(argv: list[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "LC_ALL": "C.UTF-8"}
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, "", str(exc))


def parse_updates(text: str) -> list[dict]:
    """flatpak remote-ls --updates --columns=ref,version,origin,download-size:
    one tab-separated line per ref with an update. Lines that are not a ref
    (a warning) are skipped."""
    out = []
    for line in text.splitlines():
        cols = line.split("\t")
        if len(cols) < 4 or not REF_RE.match(cols[0]):
            continue
        kind, ident, arch, branch = cols[0].split("/")
        out.append({"ref": cols[0], "kind": kind, "id": ident, "branch": branch,
                    "version": cols[1] or None, "origin": cols[2],
                    "download_size": cols[3].replace("\u00a0", " ") or None})
    return out


def check_updates(run=_run, have=None) -> dict:
    now = _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")
    if not (have or installed)():
        return {"checked": now, "installed": False, "updates": []}
    proc = run(["flatpak", "remote-ls", "--system", "--updates",
                "--columns=ref,version,origin,download-size"])
    if proc.returncode != 0:
        line = next((ln for ln in proc.stderr.splitlines() if ln.strip()), "flatpak failed")
        # from the network: one short plain line for the agent
        return {"checked": now, "installed": True, "updates": [],
                "error": re.sub(r"[^A-Za-z0-9 .,:;/()_'=-]", "?", line.strip())[:160]}
    return {"checked": now, "installed": True, "updates": parse_updates(proc.stdout)}


def save(data: dict, path: Path | None = None) -> None:
    path = path or UPDATES
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".updates.")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_updates(path: Path | None = None) -> dict | None:
    try:
        data = json.loads((path or Path(os.environ.get("AI_FLATPAK_UPDATES", UPDATES))).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-flatpak-updates",
                                description="Flatpak updates waiting for the system installation")
    p.add_argument("--json", action="store_true")
    p.add_argument("--save", action="store_true", help=f"write {UPDATES} as well")
    args = p.parse_args(argv)
    data = check_updates()
    if args.save:
        save(data)
    if args.json:
        print(json.dumps(data, indent=1))
    elif data.get("error"):
        print(f"could not check: {data['error']}", file=sys.stderr)
    elif not data["updates"]:
        print("Flatpak: everything is up to date")
    else:
        for u in data["updates"]:
            print(f"{u['ref']}  {u['version'] or ''}  {u['download_size'] or ''}".rstrip())
    return 1 if data.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
