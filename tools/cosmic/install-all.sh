#!/bin/bash
# Build and install the COSMIC desktop with lpkg: just and greetd first, then
# every component cosmic-desktop depends on, then cosmic-desktop itself, and
# last the desktop's own programs (the launcher ai-launcher, the AI agent's
# panel applet, the system panel ai-monitor, the agent's log ai-log, the AI harness Loriner, the file
# manager Stowfold, the terminal ai-terminal, Kladd with Swedish and English
# spelling dictionaries, lfs-programs: calculator, pictures, screenshots,
# clipboard history and music, and the network lab Nätlabb), and the app store ai-store when Flatpak is installed.
# Already installed packages at the recipe's version are skipped, so the
# script can be rerun after a failure.
#
#   sudo tools/cosmic/install-all.sh
#
# SKIP="name name" leaves packages out (the ISO build uses it, tools/iso/blfs.py).
#
# Expect a few hours: about 25 Rust builds. Each one downloads its crates
# from crates.io, and the git sources come from GitHub.
set -euo pipefail

: "${LPKG:=lpkg}"
recipes="${LPKG_RECIPES:-$(cd "$(dirname "$0")/../.." && pwd)/recipes}"

components=$(python3 - "$recipes/cosmic-desktop/recipe.toml" <<'PY'
import sys, tomllib
print("\n".join(tomllib.load(open(sys.argv[1], "rb"))["depends"]["run"]))
PY
)

installed_version() {
    $LPKG --json info "$1" 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin).get("version",""))' \
        || true
}

recipe_version() {
    python3 - "$recipes/$1/recipe.toml" <<'PY'
import sys, tomllib
print(tomllib.load(open(sys.argv[1], "rb"))["package"]["version"])
PY
}

# One snapshot of / before the whole desktop instead of one per package
# (lpkg keeps only its 20 newest, fewer than the packages installed here).
if command -v ai-snapshot >/dev/null && [ -z "${LPKG_SNAPSHOT:-}" ] \
        && ai-snapshot check >/dev/null 2>&1; then
    snap=$(ai-snapshot create --by lpkg "lpkg: före COSMIC (install-all.sh)")
    echo "== snapshot $snap; undo everything with: ai-snapshot rollback $snap"
fi
export LPKG_SNAPSHOT=0

# The app store needs Flatpak (docs/flatpak.md): built when it is installed.
store=""
[ -n "$(installed_version flatpak)" ] && store=ai-store

# ai-launcher has cosmic-launcher's file names, so they cannot both be there.
launcher=ai-launcher
[ -n "$(installed_version cosmic-launcher)" ] && launcher=""

for pkg in just greetd $components cosmic-desktop $launcher cosmic-applet-ai ai-monitor ai-log loriner stowfold ai-terminal kladd hunspell-dicts leptonica tesseract lfs-programs natlabb $store; do
    if [ "$(installed_version "$pkg")" = "$(recipe_version "$pkg")" ]; then
        echo "== $pkg: already installed"
        continue
    fi
    case " ${SKIP:-} " in *" $pkg "*) echo "== $pkg: skipped (SKIP)"; continue ;; esac
    echo "== $pkg"
    $LPKG --recipes "$recipes" install "$pkg"
done

cat <<'MSG'

COSMIC, Loriner and Kladd are installed (and the app store, if Flatpak was there:
otherwise see docs/flatpak.md and run this script again). To log in to COSMIC:
  systemctl enable cosmic-greeter   # becomes display-manager.service
  systemctl reboot
MSG

# Left out of cosmic-desktop since our own programs took their places.
for name in monitor store; do
    if [ -n "$(installed_version "cosmic-$name")" ] && [ -n "$(installed_version "ai-$name")" ]; then
        echo
        echo "cosmic-$name is still installed. ai-$name replaces it: lpkg remove cosmic-$name"
    fi
done
if [ -n "$(installed_version hylla)" ]; then
    echo
    echo "hylla is still installed. It is called stowfold now: lpkg remove hylla"
fi
if [ -z "$launcher" ]; then
    echo
    echo "cosmic-launcher is still installed. ai-launcher replaces it and pop-launcher:"
    echo "  lpkg install cosmic-desktop       # no longer needs them"
    echo "  lpkg remove cosmic-launcher"
    echo "  lpkg remove pop-launcher"
    echo "  lpkg install ai-launcher"
fi
