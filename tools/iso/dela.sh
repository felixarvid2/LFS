#!/usr/bin/env bash
# En färdig ISO-fil till en release på GitHub, när bara git går att nå.
#   dela.sh packa ISO KATALOG        packar och delar i filer på 390 MB, med SHA256SUMS
#   dela.sh skicka KATALOG vX.Y.Z    lägger delarna på grenen iso-vX.Y.Z (git tar 100 MB per fil)
#   dela.sh ihop COMMIT KATALOG      det omvända, i .github/workflows/release.yml
# Sedan: docs/releases/vX.Y.Z.md på main startar releasen.
set -euo pipefail
namn=ai-native-lfs.iso

case "${1:-}" in
packa)
    mkdir -p "$3"
    zstd -T0 -3 -qc "$2" | split -b 390M -d -a 2 --numeric-suffixes=1 - "$3/$namn.zst."
    summa=$(sha256sum < "$2")
    cd "$3"
    { sha256sum "$namn".zst.??; echo "${summa%% *}  $namn"; } > SHA256SUMS
    ;;
skicka)
    [[ $3 =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "versionen ska se ut som v1.2.3" >&2; exit 1; }
    (cd "$2" && grep -F "$namn.zst." SHA256SUMS | sha256sum -c --quiet)
    export GIT_INDEX_FILE GIT_AUTHOR_NAME=iso GIT_AUTHOR_EMAIL=iso@localhost
    export GIT_COMMITTER_NAME=iso GIT_COMMITTER_EMAIL=iso@localhost
    # Delarna hamnar i en egen objektkatalog och tas bort efter varje push,
    # så att repot inte växer här.
    arb=$(mktemp -d -p "$2")
    trap 'rm -rf "${arb:?}"' EXIT
    GIT_INDEX_FILE=$arb/index
    export GIT_OBJECT_DIRECTORY=$arb/objekt
    mkdir "$GIT_OBJECT_DIRECTORY"
    lagg() {    # NAMN < innehåll
        h=$(git -c core.compression=0 hash-object -w --stdin)
        git update-index --add --cacheinfo "100644,$h,$1"
        bitar+=("$GIT_OBJECT_DIRECTORY/${h:0:2}/${h:2}")
    }
    bitar=()
    lagg SHA256SUMS < "$2/SHA256SUMS"
    fore=()
    # Till adressen, inte namnet: annars pekar origin/iso-… på objekt som tas bort.
    url=$(git remote get-url origin)
    # En push per del: GitHub tar högst 2 GB åt gången.
    for del in "$2/$namn".zst.??; do
        for ((i = 0; i * 95 * 1048576 < $(stat -c %s "$del"); i++)); do
            dd if="$del" bs=95M skip="$i" count=1 status=none > "$arb/bit"
            lagg "$(basename "$del").$i" < "$arb/bit"
        done
        c=$(git commit-tree "$(git write-tree --missing-ok)" "${fore[@]}" -m "$(basename "$del")")
        git -c pack.compression=0 -c pack.window=0 push -q "$url" "$c:refs/heads/iso-$3"
        rm -f "${bitar[@]}"
        bitar=()
        fore=(-p "$c")
        echo "skickad: $(basename "$del")"
    done
    ;;
ihop)
    mkdir -p "$3"
    git show "$2:SHA256SUMS" > "$3/SHA256SUMS"
    git ls-tree --name-only "$2" | grep -F "$namn.zst." | sort | while read -r bit; do
        git cat-file blob "$2:$bit" >> "$3/${bit%.*}"
    done
    cd "$3"
    grep -F "$namn.zst." SHA256SUMS | sha256sum -c
    ;;
*) sed -n '2,6s/^# \?//p' "$0" >&2; exit 2 ;;
esac
