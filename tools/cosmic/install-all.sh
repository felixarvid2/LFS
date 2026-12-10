#!/bin/bash
# Build and install the COSMIC desktop with lpkg: just and greetd first, then
# every component cosmic-desktop depends on, then cosmic-desktop itself.
# Already installed packages at the recipe's version are skipped, so the
# script can be rerun after a failure.
#
#   sudo tools/cosmic/install-all.sh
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

for pkg in just greetd $components cosmic-desktop; do
    if [ "$(installed_version "$pkg")" = "$(recipe_version "$pkg")" ]; then
        echo "== $pkg: already installed"
        continue
    fi
    echo "== $pkg"
    $LPKG --recipes "$recipes" install "$pkg"
done

cat <<'MSG'

COSMIC is installed. To log in to it:
  systemctl enable cosmic-greeter   # becomes display-manager.service
  systemctl reboot
MSG
