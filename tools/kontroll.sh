#!/bin/bash
# Allt i repot som går att kontrollera utan laptopen:
#   - lpkg:s och agentens tester (polkit-reglerna i node om det finns)
#   - att varje recept går att läsa och att dess skript är giltig bash
#   - skalskripten
#   - systemd-enheterna, drop-in-filerna och sysusers-filen
#   - udev-reglerna
#
#   tools/kontroll.sh              med python3 i PATH
#   PYTHON=/väg/till/venv/bin/python tools/kontroll.sh
#
# Python behöver paketen i agent/pyproject.toml och pytest:
#   python3 -m venv /tmp/kv && /tmp/kv/bin/pip install -e 'agent[test]'
# GitHub Actions kör samma skript (.github/workflows/kontroll.yml).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
PY="${PYTHON:-python3}"
fail=0
step() { printf '\n== %s\n' "$1"; }
bad() { echo "FEL: $1"; fail=1; }
skip() { echo "hoppar över: $1"; }
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT

step "lpkg-tester"
"$PY" -m pytest -q lpkg/tests || bad "lpkg-testerna"

step "agentens tester"
command -v node >/dev/null || echo "(node saknas: polkit-reglernas tester hoppas över)"
(cd agent && "$PY" -m pytest -q tests) || bad "agentens tester"

step "recepten och deras skript"
"$PY" - <<'EOF' || bad "recepten"
import shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, "lpkg")
import lpkg
ctx = lpkg.Context(root=Path("/"), db_path=Path("/nonexistent"),
                   cache=Path("/nonexistent"), recipes=Path("recipes"))
recipes = lpkg._all_recipes(ctx)       # raises if one does not load
missing = [d.name for d in sorted(Path("recipes").iterdir())
           if d.is_dir() and not (d / "recipe.toml").is_file()]
if missing:
    print("kataloger utan recipe.toml: " + ", ".join(missing))
    sys.exit(1)
failed = 0
for r in recipes:
    for what, script in (("build", r.build_script), ("post_install", r.post_install),
                         ("pre_remove", r.pre_remove)):
        if not script:
            continue
        proc = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
        if proc.returncode == 0 and shutil.which("shellcheck"):
            # lpkg runs them with bash -euo pipefail
            proc = subprocess.run(["shellcheck", "-S", "error", "-s", "bash", "-"],
                                  input=script, text=True, capture_output=True)
        if proc.returncode:
            failed += 1
            print(f"{r.name} [{what}]: {(proc.stderr or proc.stdout).strip()}")
print(f"{len(recipes)} recept lästa")
sys.exit(1 if failed else 0)
EOF

step "skalskript"
# Alla spårade skript: *.sh, och filer utan ändelse vars första rad är #!…sh
# (recipes/nix/setup, system/bin/ai-set-key …)
{
    git ls-files '*.sh'
    git ls-files -z | xargs -0 awk 'FNR == 1 { if (/^#!.*[\/ ](ba|da)?sh( |$)/) print FILENAME; nextfile }'
} | sort -u > "$TMP/skript"
while IFS= read -r f; do
    bash -n "$f" || bad "$f"
done < "$TMP/skript"
echo "$(wc -l < "$TMP/skript") skript"
if command -v shellcheck >/dev/null; then
    xargs shellcheck -S error < "$TMP/skript" && echo "shellcheck: inga fel" || bad "shellcheck"
else
    echo "(shellcheck saknas)"
fi

step "systemd-enheter"
if command -v systemd-analyze >/dev/null; then
    units="$TMP/units"
    mkdir -p "$units"
    git ls-files '*.service' '*.timer' '*.socket' '*.path' '*.slice' '*.target' |
        while IFS= read -r f; do cp "$f" "$units/"; done
    # Programmen finns inte här, bara på det färdiga systemet.
    out="$(cd "$units" && systemd-analyze verify --recursive-errors=no ./* 2>&1 |
           grep -v 'is not executable: No such file or directory')"
    if [ -n "$out" ]; then
        echo "$out"
        bad "systemd-enheterna"
    else
        echo "$(ls "$units" | wc -l) enheter"
    fi

    # Drop-in-filer, var och en mot en tom enhet av rätt sort
    n=0
    while IFS= read -r f; do
        section="$(grep -m1 -oE '^\[(Service|Slice|Unit|Socket|Timer)\]' "$f" | tr -d '[]')"
        case "$section" in
            Slice) kind=slice; body="" ;;
            Service|Unit) kind=service; body=$'[Service]\nExecStart=/bin/true' ;;
            *) continue ;;
        esac
        n=$((n + 1))
        d="$TMP/dropin$n"
        mkdir -p "$d/x$n.$kind.d"
        printf '%s\n' "$body" > "$d/x$n.$kind"
        cp "$f" "$d/x$n.$kind.d/"
        out="$(cd "$d" && systemd-analyze verify --recursive-errors=no "./x$n.$kind" 2>&1)"
        if [ -n "$out" ]; then
            echo "$f: $out"
            bad "$f"
        fi
    done < <(git ls-files 'recipes/*/files/*.conf' 'system/*.conf' | xargs grep -lE '^\[(Service|Slice|Unit)\]')
    echo "$n drop-in-filer"
else
    skip "systemd-analyze saknas"
fi

if command -v systemd-sysusers >/dev/null; then
    mkdir -p "$TMP/root/etc"
    for f in system/sysusers.d/*.conf recipes/*/sysusers.conf; do
        if systemd-sysusers --root="$TMP/root" --dry-run - < "$f" >/dev/null 2>"$TMP/sysusers.err"; then
            echo "$f: OK"
        else
            cat "$TMP/sysusers.err"
            bad "$f"
        fi
    done
fi

step "udev-regler"
if udevadm verify --help >/dev/null 2>&1; then
    git ls-files 'system/udev/*.rules' 'recipes/*/files/*.rules' |
        xargs udevadm verify --no-style || bad "udev-reglerna"
else
    skip "udevadm verify saknas (systemd 254 eller nyare behövs)"
fi

echo
if [ "$fail" -eq 0 ]; then
    echo "Allt OK"
else
    echo "Något gick fel, se FEL ovan"
fi
exit "$fail"
