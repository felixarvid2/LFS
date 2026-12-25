#!/usr/bin/bash
# Efter blfs.py, före gor_iso.py: tjänsterna slås på, och det som bara hör
# till bygget tas bort. Går att köra igen.
#   sudo ISO_ARBETE=/plats tools/iso/slut.sh
set -euo pipefail
har=$(cd "$(dirname "$0")" && pwd)
source "$har/miljo.sh"
repo=$(cd "$har/../.." && pwd)
[ "$(id -u)" = 0 ] || { echo "kör med sudo" >&2; exit 1; }
mal=$LFS/usr/src/ai-native-lfs
[ -d "$mal" ] || { echo "$mal saknas" >&2; exit 1; }

# Repot i systemet får det som har ändrats under bygget.
git -c safe.directory="$mal" -C "$mal" pull -q --ff-only "$repo" HEAD
chown -R 0:0 "$mal"

chroot "$LFS" /usr/bin/env -i HOME=/root PATH=/usr/bin:/usr/sbin LC_ALL=C.UTF-8 /bin/bash -euo pipefail <<'SLUT'
systemctl enable cosmic-greeter cups avahi-daemon
# Skrivare på nätet hittas med mDNS (docs/bygglista.md, fas 6, steg 11).
install -Dm644 /usr/share/doc/nftables/ai-examples/mdns.nft /etc/nftables.d/mdns.nft
systemctl --root=/ is-enabled sshd > /dev/null 2>&1 && { echo "sshd är påslagen" >&2; exit 1; }
passwd -l root > /dev/null
ldconfig
glib-compile-schemas /usr/share/glib-2.0/schemas
update-desktop-database -q
gdk-pixbuf-query-loaders --update-cache
fc-cache -s
# Felsökningsinformationen i det som byggts för hand ur boken. Filerna från
# recepten lämnas: lpkg har deras kontrollsummor.
python3 - <<'PY'
import os, sqlite3, subprocess
db = sqlite3.connect("/var/lib/lpkg/db.sqlite")
agda = {"/" + r[0].lstrip("/") for r in db.execute("SELECT path FROM files")}
filer = {}                      # inod -> alla namn (git har hundra hårda länkar)
for top in ("/usr/lib", "/usr/libexec", "/usr/bin", "/usr/sbin"):
    for d, _, namn in os.walk(top):
        # GRUB:s moduler och kerneldel behöver sina symboler: utan dem stannar
        # starten på "Unknown command". Fast programvara körs inte här.
        if d.startswith(("/usr/lib/modules", "/usr/lib/grub", "/usr/lib/firmware")):
            continue
        for n in namn:
            p = os.path.join(d, n)
            if p in agda or os.path.islink(p) or n.endswith((".a", ".o", ".la", ".ko", ".debug")):
                continue
            try:
                with open(p, "rb") as f:
                    h = f.read(18)
                # Bara program (2) och bibliotek (3), inte objektfiler.
                if h[:4] != b"\x7fELF" or h[16] not in (2, 3):
                    continue
            except OSError:
                continue
            st = os.stat(p)
            filer.setdefault((st.st_dev, st.st_ino), []).append(p)
# strip skriver filen på plats: en kopia byts in, så att program som körs
# just nu (bash, libc) inte förändras under sig.
for p, *lankar in filer.values():
    st = os.stat(p)
    tmp = p + ".strip"
    if subprocess.run(["strip", "--strip-unneeded", "-o", tmp, p],
                      stderr=subprocess.DEVNULL).returncode == 0:
        os.chown(tmp, st.st_uid, st.st_gid)
        os.chmod(tmp, st.st_mode & 0o7777)
        os.rename(tmp, p)
        for x in lankar:
            os.link(p, tmp)
            os.rename(tmp, x)
    elif os.path.exists(tmp):
        os.unlink(tmp)
print(len(filer), "filer strippade")
PY
SLUT

# Filer som bara hör till bygget. /sources ligger utanför avbilden.
rm -rf "$LFS"/root/.cache "$LFS"/root/.cargo "$LFS"/root/.npm "$LFS"/root/.local
find "$LFS/tmp" "$LFS/var/tmp" -xdev -mindepth 1 -delete
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$LFS/etc/resolv.conf"
mv "$LFS/var/lib/iso-bygg" "$ISO_ARBETE/klara-steg.$(date +%s)" 2>/dev/null || true
# Proxyns certifikat och adress får inte följa med: avbilden får bara lita på
# certifikaten i Mozillas lista, och adressen får inte stå någonstans.
python3 - "$LFS" <<'PY'
import os, re, ssl, sys
from pathlib import Path
lfs = Path(sys.argv[1])
lista = (lfs / "sources/certdata.txt").read_text(errors="replace")
mozilla = {bytes(int(o, 8) for o in re.findall(r"\\(\d{3})", b))
           for b in re.findall(r"CKA_VALUE MULTILINE_OCTAL\n(.*?)\nEND", lista, re.S)}
fel, antal = [], 0
for d, _, namn in os.walk(lfs / "etc"):
    for p in (Path(d, n) for n in namn):
        if p.is_symlink() or not p.is_file():
            continue
        text = p.read_text(errors="replace")
        for c in re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", text, re.S):
            antal += 1
            if ssl.PEM_cert_to_DER_cert(c) not in mozilla:
                fel.append(str(p))
if len(mozilla) < 50 or antal < 50:
    sys.exit(f"certifikaten gick inte att kontrollera ({len(mozilla)} i listan, {antal} i avbilden)")
if fel:
    sys.exit("certifikat som inte är Mozillas ligger i avbilden: " + ", ".join(sorted(set(fel))))
print(antal, "certifikat, alla Mozillas")
PY
# Utskriften avgör, inte felkoden: grep ger 2 om en länk är trasig, även vid träff.
if [ -n "${https_proxy:-}" ]; then
    traff=$(grep -rlF -- "${https_proxy#*://}" "$LFS/etc" "$LFS/root" "$LFS/usr/lib/systemd" 2>/dev/null || true)
    [ -z "$traff" ] || { echo "byggdatorns proxy står kvar i avbilden: $traff" >&2; exit 1; }
fi
sync
echo "Klart: kör gor_iso.py"
