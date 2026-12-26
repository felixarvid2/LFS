#!/usr/bin/env python3
"""Generate lpkg recipes for the COSMIC desktop from a cosmic-epoch release.

cosmic-epoch (https://github.com/pop-os/cosmic-epoch) pins every COSMIC
component to an exact commit, as git submodules. This script reads those pins
for one epoch tag and writes recipes/<component>/recipe.toml with git sources
locked to the same commits, plus the meta package recipes/cosmic-desktop.

    tools/cosmic/gen-recipes.py epoch-1.12.0

The recipes are generated: change BUILD/BUILD_DEPENDS/DESCRIPTIONS here and rerun,
rather than editing them by hand. Upgrading COSMIC is the same command with a
newer tag (list them with
`git ls-remote --tags https://github.com/pop-os/cosmic-epoch`).
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

EPOCH_REPO = "https://github.com/pop-os/cosmic-epoch"
RECIPES = Path(__file__).resolve().parents[2] / "recipes"

# Components left out of cosmic-desktop, with the reason. Their recipes are
# still generated.
OPTIONAL = {
    "cosmic-store": "replaced by ai-store (recipes/ai-store)",
    "cosmic-initial-setup": "first-run wizard; the LFS install already did its job",
    "cosmic-monitor": "replaced by ai-monitor (recipes/ai-monitor)",
    "cosmic-launcher": "replaced by ai-launcher (recipes/ai-launcher)",
    "pop-launcher": "only cosmic-launcher uses it",
}

DESCRIPTIONS = {
    "cosmic-app-library": "application grid (Super+A)",
    "cosmic-applets": "panel applets: audio, network, bluetooth, battery, time, ...",
    "cosmic-bg": "wallpaper service",
    "cosmic-comp": "Wayland compositor",
    "cosmic-edit": "text editor",
    "cosmic-files": "file manager",
    "cosmic-greeter": "login screen (runs under greetd)",
    "cosmic-icons": "icon theme",
    "cosmic-idle": "idle and screen-lock daemon",
    "cosmic-initial-setup": "first-run setup wizard",
    "cosmic-launcher": "application launcher (Super)",
    "cosmic-monitor": "system monitor",
    "cosmic-notifications": "notification daemon",
    "cosmic-osd": "on-screen displays and the polkit authentication agent",
    "cosmic-osk": "on-screen keyboard",
    "cosmic-panel": "panel and dock",
    "cosmic-player": "media player (GStreamer)",
    "cosmic-randr": "display configuration tool",
    "cosmic-screenshot": "screenshot tool",
    "cosmic-session": "session manager (start-cosmic)",
    "cosmic-settings": "settings application",
    "cosmic-settings-daemon": "settings daemon",
    "cosmic-sound-theme": "sound theme",
    "cosmic-store": "app store (Flatpak)",
    "cosmic-term": "terminal",
    "cosmic-viewer": "image viewer",
    "cosmic-wallpapers": "wallpapers (git LFS)",
    "cosmic-workspaces-epoch": "workspace overview",
    "pop-launcher": "launcher backend and plugins",
    "xdg-desktop-portal-cosmic": "XDG desktop portal backend",
}

# Changed here without a new epoch: the recipe gets the version 1.12.0-2, so
# that lpkg upgrade and install-all.sh build it again. Raise the number when
# BUILD or the like changes what a component installs, and empty the table
# when the epoch changes.
RELEASE = {
    "cosmic-applets": 4,            # Stowfold, ai-terminal and ai-store in the dock
    "cosmic-session": 3,            # Stowfold and ai-terminal as default programs
    "cosmic-settings-daemon": 2,    # PrintScreen, the media keys and Super+T
}

# Rust components built with just. --locked: use the versions in Cargo.lock.
JUST_RUST = """\
just build-release --locked
just rootdir="$PKG" prefix=/usr install
"""

BUILD = {
    "cosmic-icons": 'just rootdir="$PKG" prefix=/usr install\n',
    "cosmic-sound-theme": """\
meson setup build --prefix=/usr --buildtype=release
ninja -C build
DESTDIR="$PKG" ninja -C build install
""",
    "cosmic-wallpapers": 'make install DESTDIR="$PKG" prefix=/usr\n',
    "cosmic-workspaces-epoch": """\
make all ARGS="--release --locked"
make install DESTDIR="$PKG" prefix=/usr
""",
    # The AI agent's applet (recipes/cosmic-applet-ai) goes into the default
    # panel, before the notifications. The panel leaves out applets that are
    # not installed. Users who already changed their panel add it in Settings.
    "cosmic-panel": JUST_RUST + """\
wings="$PKG/usr/share/cosmic/com.system76.CosmicPanel.Panel/v1/plugins_wings"
sed -i 's/"com.system76.CosmicAppletNotifications"/"lfs.ainative.CosmicAppletAi", &/' "$wings"
grep -q '"lfs.ainative.CosmicAppletAi", "com.system76.CosmicAppletNotifications"' "$wings"
""",
    # Our own programs before COSMIC's, which stay as the fallback: Stowfold
    # (recipes/stowfold) for folders, ai-terminal (recipes/ai-terminal) for
    # Super+T and as the terminal in Settings. The dock has no fallback: a
    # program that is not installed is an empty icon there, as COSMIC Store
    # already was. install-all.sh installs both, and the store with Flatpak.
    # What the user chooses in Settings comes before all of it.
    "cosmic-session": JUST_RUST + """\
list="$PKG/usr/share/applications/cosmic-mimeapps.list"
sed -i -E 's/^(inode\\/(directory|mount-point))=/&io.github.felixarvid2.Stowfold.desktop;/' "$list"
sed -i '/^inode\\/directory=/i x-scheme-handler/terminal=lfs.ainative.Terminal.desktop;com.system76.CosmicTerm.desktop' "$list"
[ "$(grep -c -e '^inode/.*=io.github.felixarvid2.Stowfold.desktop;com' -e '^x-scheme-handler/terminal=lfs' "$list")" = 3 ]
""",
    # PrintScreen and the media keys go to our own programs too
    # (recipes/lfs-programs). playerctl, which COSMIC calls, is not in LFS.
    # Without ai-screenshot PrintScreen still opens cosmic-screenshot.
    "cosmic-settings-daemon": JUST_RUST + """\
actions="$PKG/usr/share/cosmic/com.system76.CosmicSettings.Shortcuts/v1/system_actions"
sed -i 's/Terminal: "cosmic-term"/Terminal: "command -v ai-terminal >\\/dev\\/null \\&\\& exec ai-terminal; exec cosmic-term"/' "$actions"
grep -q 'Terminal: "command -v ai-terminal >/dev/null && exec ai-terminal; exec cosmic-term"' "$actions"
sed -i -e 's/"playerctl \\(play-pause\\|next\\|previous\\)"/"ai-music key \\1"/' \\
       -e 's/"cosmic-screenshot"/"command -v ai-screenshot >\\/dev\\/null \\&\\& exec ai-screenshot; cosmic-screenshot"/' "$actions"
[ "$(grep -c 'ai-music key\\|exec ai-screenshot' "$actions")" = 4 ]
""",
    # Firefox is a Flatpak here and not there from the start: without it the
    # dock shows a grey icon that does nothing. Pin it after installing it.
    "cosmic-applets": JUST_RUST + """\
dock="$PKG/usr/share/cosmic/com.system76.CosmicAppList/v1/favorites"
sed -i -e 's/com.system76.CosmicFiles/io.github.felixarvid2.Stowfold/' -e 's/com.system76.CosmicTerm/lfs.ainative.Terminal/' \\
    -e 's/com.system76.CosmicStore/lfs.ainative.Store/' \\
    -e '/"firefox"/d' "$dock"
[ "$(grep -c -e io.github.felixarvid2.Stowfold -e lfs.ainative.Terminal -e lfs.ainative.Store "$dock")" = 3 ]
""",
    "pop-launcher": """\
just build-release --locked
just rootdir="$PKG" install
""",
    # The upstream install target only covers the binaries and the D-Bus
    # policy; the rest is in debian/ and assumes Debian's PAM layout.
    "cosmic-greeter": JUST_RUST.replace("install\n", "install-debian\n") + """\
install -Dm644 cosmic-greeter.toml       "$PKG/etc/greetd/cosmic-greeter.toml"
install -Dm644 "$RECIPE_DIR/cosmic-greeter.pam" "$PKG/etc/pam.d/cosmic-greeter"
install -Dm644 debian/cosmic-greeter.sysusers "$PKG/usr/lib/sysusers.d/cosmic-greeter.conf"
install -Dm644 debian/cosmic-greeter.tmpfiles "$PKG/usr/lib/tmpfiles.d/cosmic-greeter.conf"
install -Dm644 debian/cosmic-greeter.service  "$PKG/usr/lib/systemd/system/cosmic-greeter.service"
install -Dm644 debian/cosmic-greeter-daemon.service \\
    "$PKG/usr/lib/systemd/system/cosmic-greeter-daemon.service"
# Debian leaves [Install] to debconf; restore it so that
# `systemctl enable cosmic-greeter` makes it the display manager.
sed -i 's/^#\\[Install\\]$/[Install]/; s/^#Alias=display-manager.service$/Alias=display-manager.service/' \\
    "$PKG/usr/lib/systemd/system/cosmic-greeter.service"
grep -qx 'Alias=display-manager.service' "$PKG/usr/lib/systemd/system/cosmic-greeter.service"
""",
}

HOOKS = {
    "cosmic-greeter": """\
[hooks]
post_install = '''
if [ "$LPKG_ROOT" = / ]; then
    command -v systemd-sysusers >/dev/null || {
        echo "systemd-sysusers is missing: rebuild systemd with -D sysusers=true (docs/bygglista.md, fas 3)" >&2
        exit 1; }
    systemd-sysusers /usr/lib/sysusers.d/cosmic-greeter.conf
    systemd-tmpfiles --create /usr/lib/tmpfiles.d/cosmic-greeter.conf
fi
'''
""",
}

# BLFS libraries each component links to directly (readelf NEEDED of the test
# builds 2026-12-10; libudev, libdbus and libstdc++ come with LFS itself).
# Register them with `lpkg adopt` under these names; lpkg only warns when a
# build dependency is missing. Libraries loaded at run time are not listed:
# libwayland-client, libEGL and libvulkan (Wayland, Mesa/libglvnd and
# Vulkan-Loader in phase 4) are opened with dlopen by wgpu and friends.
XKB = "libxkbcommon"
BUILD_DEPENDS = {
    "cosmic-app-library": [XKB],
    "cosmic-applets": [XKB],
    "cosmic-bg": ["dav1d"],                      # AVIF wallpapers
    "cosmic-comp": ["seatd", "libinput", "libdisplay-info", "mesa", "pixman",
                    XKB],
    "cosmic-edit": ["glib", XKB],
    "cosmic-files": ["glib", XKB],
    # bindgen for PAM needs libclang (the BLFS LLVM page, with Clang).
    "cosmic-greeter": ["linux-pam", "llvm", "dav1d", XKB],
    "cosmic-launcher": [XKB],
    "cosmic-monitor": [XKB],
    "cosmic-notifications": [XKB],
    "cosmic-osd": [XKB],
    "cosmic-osk": [XKB],
    "cosmic-panel": [XKB],
    "cosmic-player": ["glib", "gstreamer", "gst-plugins-base", XKB],
    "cosmic-settings": ["dav1d", XKB],
    "cosmic-settings-daemon": ["pipewire"],
    "cosmic-store": ["flatpak", XKB],          # libflatpak (recipes/flatpak)
    "cosmic-term": [XKB],
    "cosmic-viewer": ["dav1d", XKB],
    "cosmic-workspaces-epoch": ["mesa", XKB],
    "xdg-desktop-portal-cosmic": ["glib", "mesa", "pipewire", XKB],
}

RUN_DEPENDS = {
    "cosmic-greeter": ["greetd", "cosmic-comp"],
    "cosmic-store": ["flatpak"],
}

NO_RUST = {"cosmic-icons", "cosmic-sound-theme", "cosmic-wallpapers"}
LFS = {"cosmic-wallpapers"}


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, text=True,
                          capture_output=True).stdout.strip()


def read_epoch(tag: str) -> list[tuple[str, str, str]]:
    """[(path, url, commit)] of the submodules at the given epoch tag."""
    with tempfile.TemporaryDirectory() as tmp:
        git("clone", "--quiet", "--depth", "1", "--branch", tag, EPOCH_REPO, tmp)
        urls = {}
        for line in git("config", "-f", ".gitmodules", "--get-regexp",
                        r"submodule\..*\.url", cwd=Path(tmp)).splitlines():
            key, url = line.split(None, 1)
            name = key.removeprefix("submodule.").removesuffix(".url")
            path = git("config", "-f", ".gitmodules", f"submodule.{name}.path", cwd=Path(tmp))
            urls[path] = re.sub(r"(\.git)?/?$", "", url.strip())
        out = []
        for line in git("ls-tree", "HEAD", cwd=Path(tmp)).splitlines():
            mode, kind, commit, path = line.split(None, 3)
            if kind == "commit":
                out.append((path, urls[path], commit))
    return sorted(out)


def recipe(path: str, url: str, commit: str, version: str, tag: str) -> str:
    build_deps = ["just"] if path != "cosmic-sound-theme" and path not in {"cosmic-wallpapers"} else []
    if path not in NO_RUST:
        build_deps = ["rustc", *build_deps]
    if path == "cosmic-sound-theme":
        build_deps = ["meson"]
    build_deps += BUILD_DEPENDS.get(path, [])
    source = f'[[source]]\ngit = "{url}"\ncommit = "{commit}"\n'
    if path in LFS:
        source += "lfs = true\n"
    depends = f"[depends]\nbuild = {toml_list(build_deps)}\n"
    if path in RUN_DEPENDS:
        depends += f"run = {toml_list(RUN_DEPENDS[path])}\n"
    script = BUILD.get(path, JUST_RUST)
    if path in RELEASE:
        version += f"-{RELEASE[path]}"
    return (
        f"# Generated by tools/cosmic/gen-recipes.py from cosmic-epoch {tag}.\n"
        f"# Edit the generator, not this file.\n\n"
        f'[package]\nname = "{path}"\nversion = "{version}"\n'
        f'description = "COSMIC {DESCRIPTIONS.get(path, path)}"\n\n'
        f"{source}\n{depends}\n[build]\nscript = '''\n{script}'''\n"
        + (f"\n{HOOKS[path]}" if path in HOOKS else "")
    )


def toml_list(items: list[str]) -> str:
    return "[" + ", ".join(f'"{i}"' for i in items) + "]"


def meta(components: list[str], version: str, tag: str) -> str:
    wanted = [c for c in components if c not in OPTIONAL]
    left_out = "\n".join(f"#   {c}: {why}" for c, why in OPTIONAL.items())
    return (
        f"# Generated by tools/cosmic/gen-recipes.py from cosmic-epoch {tag}.\n"
        f"# Meta package: depends on every COSMIC component of the epoch except\n"
        f"{left_out}\n"
        f"# Install the components first: tools/cosmic/install-all.sh\n\n"
        f'[package]\nname = "cosmic-desktop"\nversion = "{version}"\n'
        f'description = "COSMIC desktop environment (epoch {version})"\n\n'
        f"[depends]\nrun = [\n" + "".join(f'    "{c}",\n' for c in wanted) + "]\n\n"
        f"[build]\nscript = '''\ntrue\n'''\n"
    )


def main() -> int:
    if len(sys.argv) != 2 or not sys.argv[1].startswith("epoch-"):
        print(__doc__, file=sys.stderr)
        return 2
    tag = sys.argv[1]
    version = tag.removeprefix("epoch-")
    components = read_epoch(tag)
    for path, url, commit in components:
        d = RECIPES / path
        d.mkdir(parents=True, exist_ok=True)
        (d / "recipe.toml").write_text(recipe(path, url, commit, version, tag))
        print(f"{path:28} {commit[:12]}  {url}")
    d = RECIPES / "cosmic-desktop"
    d.mkdir(parents=True, exist_ok=True)
    (d / "recipe.toml").write_text(meta([p for p, _, _ in components], version, tag))
    print(f"cosmic-desktop: {len(components) - len(OPTIONAL)} components")
    return 0


if __name__ == "__main__":
    sys.exit(main())
