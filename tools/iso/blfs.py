#!/usr/bin/env python3
"""Bygger fas 3-6 i docs/bygglista.md i $LFS: BLFS-paketen med bokens egna
kommandon, och recepten i det här repot med lpkg, i bygglistans ordning.

    blfs.py lista                vad som ska byggas, och vad som är klart
    blfs.py skript SIDA          visar skriptet för ett paket
    blfs.py hamta                hämtar källkoden (MD5 från boken kontrolleras)
    blfs.py bygg [--till NAMN]   bygger vidare där det slutade

Sidor som finns i $BLFS_DEV (utvecklingsboken, för paket med säkerhets-
rättningar) går före $BLFS_BOK (13.1). Det som skiljer sig från boken står i
STEG nedanför: `kor` är blocken som körs (annars alla utom testerna), `byt`
är ändringar i kommandona. Orsakerna står i docs/bygglista.md.
"""
import concurrent.futures
import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from bok import html, las
from lfs import JOBB, KLAR, LFS, LOGG, TEST

BOK = Path(os.environ["BLFS_BOK"])
DEV = Path(os.environ["BLFS_DEV"])
KALLOR = Path(os.environ["KALLOR"]) / "blfs"
UNITS = "https://www.linuxfromscratch.org/blfs/downloads/13.1-systemd/blfs-systemd-units-20251204.tar.xz"
UNITS_FORE = "tar -xf ../blfs-systemd-units-*.tar.xz --strip-components=1 --one-top-level=units\n"


def S(sida, kor=None, byt=(), fore="", efter="", namn="", mer=(), id=""):
    return dict(sida=sida, kor=kor, byt=byt, fore=fore, efter=efter,
                namn=namn, mer=mer, id=id or sida)


def recept(*namn):
    """Recept i repot, byggda och installerade med lpkg."""
    return [dict(id=f"recept/{n}", recept=n) for n in namn]


def eget(id, skript, mer=()):
    return dict(id=f"eget/{id}", skript=skript, mer=mer)


MOD = "general/python-modules#"
BER = "general/python-dependencies#"
PYCAIRO = [("--buildtype=release", "--buildtype=release -D pycairo=disabled")]

FAS3 = [
    # /etc/profile läser /etc/profile.d (bokens kapitel 9 gör det inte), och
    # pathprepend och pathappend behövs av Rust- och Xorg-sidorna.
    # start-cosmic läser in profilen från ett skal med TERM=linux, och ska ändå få
    # språket ur /etc/locale.conf: bara en konsol där någon skriver får C.UTF-8.
    S("postlfs/profile", None, [("> ~/", "> /etc/skel/"),
      ('if [[ "$TERM" = linux ]]; then', 'if [[ "$TERM" = linux && $- = *i* ]]; then')], fore="mkdir -p /etc/skel\n",
      efter="cp /etc/skel/.bash* /etc/skel/.profile /root/", namn="-"),
    # 1. Certifikat
    S("general/libtasn1", [0, 1]),
    S("postlfs/p11-kit", [0, 1, 2, 3]),
    # make-ca hämtar certdata.txt själv, men inte genom en proxy: hämtad i förväg.
    S("postlfs/make-ca", [0, 1, 2, 3],
      [("/usr/sbin/make-ca -g", "/usr/sbin/make-ca -C /sources/certdata.txt")]),
    # 2. Byggverktyg och gemensamma bibliotek
    S(MOD + "docutils", [1, 2]), S(MOD + "Mako"), S(MOD + "cython", [0, 1]), S(MOD + "PyYAML"),
    S("general/libxml2", [0, 1, 5], [("-D icu=enabled", "")]),
    S("general/libxslt"),
    S("general/libunistring"), S("general/libidn2"), S("basicnet/libpsl"), S("basicnet/nghttp2"),
    S("general/libuv", [0, 2]), S("general/libarchive"),
    # docbook-xml är en zip-fil, som packas upp med bsdtar ur libarchive.
    S("pst/docbook"), S("pst/docbook-xsl", [0, 2, 4]), S("basicnet/curl"),
    S("general/cmake", [0, 1], [("./bootstrap ", f"./bootstrap --parallel={JOBB} ")]),
    S("general/popt", [0, 2]), S("general/json-c", [0, 2]), S("general/lzo"), S("general/libpng"),
    S("general/nasm", [1, 2]), S("general/libjpeg"), S("general/libusb", [0, 2]),
    S("general/libgpg-error"), S("general/libgcrypt"), S("general/duktape"), S("general/lua"),
    # 3. PAM, med kryptering och TPM2 innan systemd byggs om
    S("postlfs/linux-pam", [1, 4, 6, 7]),
    S("postlfs/shadow", [0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11]),
    S("postlfs/libcap", [0, 1, 2], [("make -C pam_cap", "make -C pam_cap FORCELINKPAM=yes")], namn="libcap"),
    S("general/libaio", [0, 2, 3]), S("postlfs/lvm2", [0, 5, 6]), S("postlfs/cryptsetup"),
    *recept("tpm2-tss"),
    S("general/systemd", [0, 1, 2, 3, 4, 6], [("-D sysusers=false", "-D sysusers=true")],
      efter="systemd-sysusers --version | head -n 1"),
    # 4. Administration. sshd slås inte på: live-användaren har ett känt lösenord.
    S("postlfs/sudo"),
    S("postlfs/openssh", [0, 1, 2, 3, 6, 7], [("make install-sshd", "make -C units install-sshd")],
      fore=UNITS_FORE, efter="systemctl disable sshd", mer=[UNITS]),
    S("postlfs/nano"),
    # 5. Nätverksverktyg
    S("basicnet/wget"),
    S("general/git", [0, 3, 6], [("make", "make NO_RUST=1")]),
    S("basicnet/libnl", [0, 1]),
    # 6. Behörigheter
    S("general/glib2", [0, 1, 2, 3, 4, 5, 6, 8]), S("general/libgudev"),
    S("general/vala", None, [("./configure --prefix=/usr", "./configure --prefix=/usr --disable-valadoc")]),
    S("postlfs/polkit", [0, 1, 2, 3], [("-D tests=true", "-D tests=false")]),
    S(MOD + "pygobject3", [1, 2], PYCAIRO),
    # 7. Wifi och nätverk
    S("basicnet/wpa_supplicant", [0, 1, 2, 3, 4, 5],
      [("CONFIG_CTRL_IFACE_DBUS_INTRO=y", "CONFIG_CTRL_IFACE_DBUS_INTRO=y\nCONFIG_SAE=y")]),
    S("basicnet/iw"), S("basicnet/libndp"), S("postlfs/nettle"), S("postlfs/gnutls"),
    S("general/slang"), S("general/newt", None, [("--with-gpm-support", "")]),
    S("basicnet/networkmanager", [0, 1, 2, 3, 5, 6, 9, 10],
      [("--buildtype=release", "--buildtype=release -D crypto=gnutls")],
      efter="groupadd -fg 86 netdev\nsystemctl disable systemd-networkd systemd-networkd-wait-online"),
    *recept("wireless-regdb"),
    # 8. Diskar
    S("postlfs/btrfs-progs", [0, 4]), S("postlfs/dosfstools"), S("postlfs/efivar"),
    S("postlfs/efibootmgr", [0, 1]), S("postlfs/gptfdisk"), S("postlfs/smartmontools", [0, 1]),
    # 9-10. Brandvägg och sandlådor
    *recept("libmnl", "libnftnl", "nftables"),
    S("general/libseccomp"), S("general/bubblewrap", [0, 2]),
    # 11. Hårdvara och ström
    S("general/hwdata"), S("general/pciutils"), S("general/usbutils"), S("general/lm-sensors"),
    S("general/upower"), S("general/power-profiles-daemon", [0, 1, 2]),
    S("general/acpid", [0, 1, 3], [("make install-acpid", "make -C units install-acpid")],
      fore=UNITS_FORE, mer=[UNITS]),
    S("general/libical", [0, 3]), S("general/bluez", [0, 1, 2, 6]),
    # 12. Minne och standardinställningar
    *recept("desktop-defaults"),
]

GRAFIK_XORG = """
export XORG_PREFIX=/usr
cat > /etc/profile.d/xorg.sh << "SLUT"
XORG_PREFIX="/usr"
XORG_CONFIG="--prefix=$XORG_PREFIX --sysconfdir=/etc --localstatedir=/var --disable-static"
export XORG_PREFIX XORG_CONFIG
SLUT
"""


def xorg(sida, sort, block, namn, efter=""):
    """Sidorna med många paket: källorna hämtas till $KALLOR/blfs/xorg-SORT."""
    s = S(sida, [0, *block], efter=efter, namn=namn, id=sida,
          fore=f"mkdir {sort}\ncp /sources/blfs/xorg-{sort}/* {sort}/\n")
    # Bokens block 1 hämtar paketen i katalogen, och resten körs där.
    s["efter0"] = f"cd {sort}\nmd5sum -c ../*.md5"
    return s


FAS4 = [
    S("general/freetype2", [1, 2], id="general/freetype2-1"),
    S("general/harfbuzz", None, [("-D graphite2=enabled", "")]),
    S("general/freetype2", [1, 2], id="general/freetype2-2"),
    S("general/fontconfig"),
    eget("xorg-miljo", GRAFIK_XORG),
    S("x/util-macros"), S("x/xorgproto"), S("x/libXau"), S("x/libXdmcp"), S("x/xcb-proto", [0, 1]),
    S("x/libxcb"),
    xorg("x/x7lib", "lib", [2, 5], "xorg-libs"),
    S("x/xkeyboard-config", [0, 2]),
    *recept("libglvnd"),
    S("general/pixman"), S("x/libdrm"), S("general/wayland"), S("general/wayland-protocols"),
    S("general/libxkbcommon"), S("general/llvm", [0, 1, 2, 3, 4, 6]),
    S("general/spirv-headers"), S("general/spirv-tools"), S("x/glslang"),
    S("x/vulkan-headers"), S("x/vulkan-loader", [0, 2]),
    S("multimedia/libva", id="multimedia/libva-1"),
    S("x/mesa", [2, 4], [
        ("-D gallium-drivers=auto", "-D gallium-drivers=radeonsi,llvmpipe,zink"),
        ("-D vulkan-drivers=auto", "-D vulkan-drivers=amd,swrast -D glvnd=enabled")]),
    S("multimedia/libva", id="multimedia/libva-2"),
    S("x/libepoxy"), S("x/libxcvt"),
    S("x/xbitmaps"), S("x/xcb-util"),
    xorg("x/x7app", "app", [2, 4, 6], "xorg-apps"),
    # efter x7app: typsnitten behöver mkfontscale och bdftopcf
    xorg("x/x7font", "font", [2, 4, 6], "xorg-fonts"),
    S("x/xwayland", [0, 3]),
    *recept("linux-firmware", "linux", "nvidia-open", "nvidia-utils", "switcheroo-control", "gpu-mode",
            "mesa-demos", "vulkan-tools"),
]

FAS5 = [
    S("general/libssh2"),
    S("general/rust", [0, 1, 2, 6, 7, 9]),
    *recept("goose"),
    eget("agenten", "/usr/src/ai-native-lfs/system/install-agent.sh"),
]

# FFmpeg: bara biblioteken som finns här, och inget som gör programmet
# omöjligt att dela vidare (--enable-nonfree, fdk-aac).
FFMPEG = [(f"--enable-{x}", "") for x in (
    "nonfree", "libaom", "libass", "libfdk-aac", "libmp3lame", "libopus", "libvorbis",
    "libvpx", "libx264", "libx265", "libsvtav1")]

FAS6 = [
    # 1. Ljud
    S("multimedia/alsa-lib", [0, 2]), S("multimedia/alsa-utils", [0, 1]), S("multimedia/sbc"),
    S("multimedia/v4l-utils", [0, 1, 2]), S("multimedia/fdk-aac"),
    S("multimedia/pipewire"), S("multimedia/wireplumber", [0, 1, 2, 4]),
    # 2. Typsnitt
    *recept("desktop-fonts", "noto-emoji", "adwaita-cursors"),
    # 3. Inmatning och session
    S("general/seatd"), S("general/mtdev"),
    S("x/x7driver#libevdev"), S("x/x7driver#libinput", [0, 1]),
    *recept("libdisplay-info"), S("x/libei", [0, 2]),
    # 4. Gemensamma skrivbordsbibliotek
    S("basicnet/glib-networking", None,
      [("-D libproxy=disabled", "-D libproxy=disabled -D gnome_proxy=disabled")]),
    S("basicnet/libsoup3"), S("general/json-glib", [0, 3]), S("general/shared-mime-info"),
    # Dess index.theme behövs för att något program ska hitta sin ikon.
    S("x/hicolor-icon-theme"),
    S("general/fribidi"), S("x/cairo"), S("x/pango", [0, 3]),
    S("x/gdk-pixbuf", [0, 2, 3], id="x/gdk-pixbuf-1"), S("general/lcms2"),
    S("general/cargo-c", [1, 2], fore="cp ../Cargo.lock .\n",
      mer=["https://github.com/lu-zero/cargo-c/releases/download/v0.10.24/Cargo.lock"]), S("general/librsvg"),
    S("general/glycin", [1, 2, 4],
      [("-D tests=false", "-D tests=false -D loaders=glycin-image-rs,glycin-svg -D vapi=false")]),
    S("x/gdk-pixbuf", [0, 2, 3], id="x/gdk-pixbuf-2"),
    S("postlfs/fuse", [0, 3, 4]),
    # 5. Media
    S("multimedia/dav1d"), S("multimedia/gstreamer10", [0, 2]), S("multimedia/gst10-plugins-base"),
    S("multimedia/gst10-plugins-good"), S("multimedia/ffmpeg", [0, 1, 4], FFMPEG),
    S("multimedia/gst10-libav"), S("multimedia/gst10-plugins-bad"),
    # 6. Skrivbordstjänster
    S("x/libnotify", [0, 2], [("-D man=false", "-D man=false -D tests=false")]),
    # Administratörerna är gruppen wheel här (ai-install, sudo, polkit).
    S("general/accountsservice", [0, 1, 2, 3], [("-D admin_group=adm", "-D admin_group=wheel")]),
    S("basicnet/geoclue2", [0, 1], [("-D nmea-source=false", "-D nmea-source=false "
      "-D 3g-source=false -D cdma-source=false -D modem-gps-source=false")]),
    S("gnome/libsecret", [0, 2]), S("general/libassuan", [0, 2]), S("general/libksba"),
    S("general/npth"),
    S("postlfs/gnupg", [0, 2], [("../configure --prefix=/usr", "../configure --prefix=/usr --disable-ldap")]),
    # Installationsskriptet stannar utan gtk-update-icon-cache, som hör till GTK,
    # och länkar libgcr-3 till ett bibliotek som bara byggs med GTK.
    S("gnome/gcr", [1, 3], [("-D gtk_doc=false", "-D gtk_doc=false -D gtk=false"),
      ("mkdir build", "sed -i '/gtk-update-icon-cache/d' meson_post_install.py\nmkdir build")],
      efter="rm -f /usr/lib/libgcr-3.so"),
    S("gnome/gnome-keyring"), S("general/iso-codes"), S("general/desktop-file-utils"),
    S("basicnet/lynx"), S("pst/xmlto"), S("xsoft/xdg-utils"),
    S("general/xdg-user-dirs", efter="systemctl enable --global xdg-user-dirs"),
    S("general/keyutils", [0, 1]), S("general/libatasmart"),
    S(BER + "vcs_versioning"), S(BER + "setuptools_scm"), S(BER + "pathspec"), S(BER + "pluggy"),
    S(BER + "poetry-core"), S(BER + "tomlkit"), S(BER + "trove-classifiers"), S(BER + "hatchling"),
    S(MOD + "pygments", [0, 1]),
    S("general/libbytesize"), S("general/libnvme"), S("general/libblockdev"), S("general/udisks2"),
    S("gnome/gcr4", [0, 2], [("-D gtk_doc=false", "-D gtk_doc=false -D gtk4=false")],
      namn="gcr4"),
    *recept("libmtp"),
    S("gnome/gsettings-desktop-schemas"),
    S("gnome/gvfs", None, [("-D fuse=false", "-D cdda=false"), ("-D mtp=false", "")]),
    # 7. Portaler
    S("x/xdg-desktop-portal", [0, 2]), S("general/libportal", [1, 2, 4]),
    # 11. Utskrift, före COSMIC så att Stowfold och Kladd hittar den
    S("general/libdaemon", [0, 2]),
    S("basicnet/avahi", [0, 1, 2, 3, 4, 5], [("--disable-qt3", "--disable-gtk3 --disable-qt3")]),
    S("pst/cups", [0, 1, 3, 4, 5, 6, 8, 9], [("#firefox#", "#xdg-open#")]),
    S("general/tiff"), S("general/libexif"), S("general/openjpeg2", [0, 2]),
    S("general/brotli", [0, 1]), S("general/qpdf"),
    S("general/poppler", [0, 1, 3, 4], [("-D ENABLE_QT5=OFF", "-D ENABLE_QT5=OFF -D ENABLE_QT6=OFF "
      "-D ENABLE_BOOST=OFF -D ENABLE_NSS3=OFF -D ENABLE_GPGME=OFF")]),
    S("general/pdfio"),
    S("pst/mupdf", None, [("make build=release", "make HAVE_GLUT=no build=release"),
                          ("make prefix=/usr", "make HAVE_GLUT=no prefix=/usr")]),
    S("pst/gs", [0, 1, 2, 3, 4, 5, 6]), S("pst/libcupsfilters", None, [("--disable-static", "--disable-static --without-jpegxl")]), S("pst/libppd"),
    S("pst/cups-filters"), S("pst/cups-browsed", [0, 1, 2]),
    # 12. Flatpak
    S("postlfs/gpgme"), S("general/libxmlb"), S("general/libfyaml"),
    S(MOD + "lxml"), S("pst/itstool"),
    S("general/appstream", [0, 1], [("-D stemming=false", "-D stemming=false -D man=false")]), S("general/xdg-dbus-proxy"),
    *recept("pyparsing", "libostree", "flatpak"),
    # 8. COSMIC och de egna programmen
    # Bakgrundsbilderna ligger i git-LFS. Nekas de här, till exempel av en proxy,
    # får avbilden två egna enkla bakgrunder i stället (tools/iso/recept).
    eget("cosmic", """cd /usr/src/ai-native-lfs
if ! lpkg install cosmic-wallpapers; then
    lpkg --recipes tools/iso/recept install cosmic-wallpapers
    export SKIP=cosmic-wallpapers
fi
tools/cosmic/install-all.sh"""),
    *recept("ai-installer"),
    # Nätlabbs program
    S("basicnet/libpcap"),
    *recept("dnsmasq", "dhclient", "libyang", "frr", "openvswitch", "tcpdump", "iperf3",
            "hostapd", "ppp", "rp-pppoe"),
    # 13. Containrar och Nix
    S("general/abseil-cpp"), S("general/protobuf"),
    *recept("go", "conmon", "crun", "passt", "catatonit", "netavark", "podman", "distrobox", "nix"),
    # Säkerhetsuppdateringar av LFS-paketen
    *recept("openssl", "expat", "pcre2", "util-linux", "vim", "xz", "zlib", "d-bus", "libffi",
            "patch", "pkgconf", "shadow"),
]
STEG = FAS3 + FAS4 + FAS5 + FAS6
ARKIV = re.compile(r"\.(tar\.\w+|tgz|tbz2|zip|patch|patch\.gz)$|/Cargo\.lock$")
# Testdata och dokumentation som inte används.
INTE = re.compile(r"^db-|lua.*tests|xmlts|docs?[-.]|htmldocs|-xdoc|freetype-doc|libnl-doc|Linux-PAM.*docs")


def sida(steg) -> tuple[Path, str]:
    namn, _, del_ = steg["sida"].partition("#")
    dev = DEV / f"{namn}.html"
    return (dev if dev.exists() else BOK / f"{namn}.html"), del_


def kallor(steg) -> list[tuple[str, str]]:
    """[(adress, md5)], paketets egen källkod först."""
    ut: dict[str, str] = {}
    if "sida" in steg:
        text = html(*sida(steg))
        # Bara listan med hämtningar: beroenden och länkar i texten ska inte med.
        for m in re.finditer(r'href=\s*"((?:https?|ftp)://[^"]+)"', text):
            url = m[1].replace("&amp;", "&")
            if not ARKIV.search(url) or INTE.search(url.rsplit("/", 1)[1]) or url in ut:
                continue
            efter = text[m.end():m.end() + 900]
            nasta = re.search(r'href=\s*"(?:https?|ftp)://', efter)
            md5 = re.search(r"MD5\s+sum:\s*([0-9a-f]{32})", efter[:nasta.start() if nasta else None])
            ut[url] = md5[1] if md5 else ""
    for url in steg.get("mer", ()):
        ut.setdefault(url, "")
    return list(ut.items())


def namn_version(steg) -> tuple[str, str]:
    titel = las(*sida(steg)).titel.split(" with ")[0].replace(" ", "-")
    m = re.fullmatch(r"(.+?)-(v?\d[\w.-]*)", titel)
    if not m:
        return steg["namn"], "13.1"
    return (steg["namn"] or m[1].lower()), m[2]


def skript(steg) -> str:
    huvud = "set -e -o pipefail\nshopt -u expand_aliases\n"
    if "recept" in steg:
        return f"{huvud}LPKG_SNAPSHOT=0 lpkg install {steg['recept']}\n"
    if "skript" in steg:
        return huvud + steg["skript"] + "\n"
    s = las(*sida(steg))
    kvar = list(steg["byt"])
    delar = []
    for i, (_, text) in enumerate(s.block):
        if steg["kor"] is not None and i not in steg["kor"]:
            continue
        if steg["kor"] is None and TEST.match(text):
            continue
        for a, b in steg["byt"]:
            if a in text:
                text = re.sub(rf"^(\s*){a}\b", rf"\1{b}", text, flags=re.M) if a == "make" \
                    else text.replace(a, b)
                kvar = [k for k in kvar if k[0] != a]
        # `a && b` där a misslyckas stoppar inte ett skript med set -e.
        text = re.sub(r"[ \t]*&&[ \t]*$", "", text, flags=re.M)
        if re.search(r"<(username|server_ip|version|PREFIX)>", text):
            raise SystemExit(f"{steg['id']} [{i}]: ej ifyllt: {text[:80]}")
        delar.append(f"# boken, {steg['sida']} block {i}\n{text}")
        if i == 0 and "efter0" in steg:
            delar.append(steg["efter0"])
    if steg["kor"] and max(steg["kor"]) >= len(s.block):
        raise SystemExit(f"{steg['id']}: boken har bara {len(s.block)} block")
    if kvar:
        raise SystemExit(f"{steg['id']}: finns inte i boken längre: {kvar}")
    k = [u.rsplit("/", 1)[1] for u, _ in kallor(steg)]
    bygg = "/sources/bygg-blfs"
    ut = f"{huvud}rm -rf {bygg}\nmkdir {bygg}\ncd {bygg}\n"
    if k:
        ut += "".join(f"ln -s /sources/blfs/{n} .\n" for n in k)
    if steg["sida"] == "postlfs/libcap" and not k:
        ut += "ln -s /sources/libcap-*.tar.xz .\n"
        k = ["libcap-*.tar.xz"]
    if k and re.search(r"\.(tar\.\w+|tgz|tbz2)$", k[0]):
        ut += (f"mkdir kalla\ntar -C kalla --no-same-owner -xf {k[0]}\n"
               "d=$(find kalla -mindepth 1 -maxdepth 1 -type d | head -n 1)\n"
               "mv \"$d\" .\ncd \"${d#kalla/}\"\n")
    elif k and k[0].endswith(".zip"):
        ut += f"mkdir kalla\ncd kalla\nbsdtar -xf ../{k[0]}\n"
    ut += steg["fore"] + "\n".join(delar) + "\n" + steg["efter"] + "\n"
    ut += f"cd /\nrm -rf {bygg}\nldconfig\n"
    if steg["namn"] != "-":
        n, v = namn_version(steg)
        ut += f"lpkg adopt '{n}' '{v}' --description 'BLFS 13.1'\n"
    return ut


def hamta_en(url: str, md5: str, plats: Path) -> str:
    mal = plats / url.rsplit("/", 1)[1]
    fel = ""
    if not mal.exists():
        plats.mkdir(parents=True, exist_ok=True)
        namn = mal.name
        # Reserv: LFS-projektets egna speglar.
        for u in (url, f"https://ftp.osuosl.org/pub/blfs/13.1/{namn[0]}/{namn}",
                  f"https://ftp.osuosl.org/pub/blfs/svn/{namn[0]}/{namn}"):
            tmp = mal.with_name(mal.name + ".del")
            r = subprocess.run(["curl", "-fsSL", "--retry", "3", "-m", "900", "-o", tmp, u],
                               capture_output=True, text=True)
            if r.returncode == 0:
                if md5 and hashlib.md5(tmp.read_bytes()).hexdigest() != md5:
                    fel = "fel MD5"
                    tmp.unlink()
                    continue
                tmp.rename(mal)
                return ""
            fel = r.stderr.strip()[-120:]
        return f"{url}: {fel}"
    if md5 and hashlib.md5(mal.read_bytes()).hexdigest() != md5:
        return f"{mal}: fel MD5"
    return ""


def hamta() -> None:
    jobb = {(u, m, KALLOR) for s in STEG for u, m in kallor(s)}
    for s in STEG:
        if "sida" in s and s["sida"] in ("x/x7lib", "x/x7font", "x/x7app"):
            sort = s["sida"][4:]
            for m, n in re.findall(r"^([0-9a-f]{32})\s+(\S+)$", las(*sida(s)).block[0][1], re.M):
                jobb.add((f"https://www.x.org/pub/individual/{sort}/{n}", m, KALLOR / f"xorg-{sort}"))
    with concurrent.futures.ThreadPoolExecutor(8) as p:
        fel = [f for f in p.map(lambda j: hamta_en(*j), sorted(jobb, key=str)) if f]
    print(*fel, f"{len(jobb) - len(fel)} av {len(jobb)} hämtade", sep="\n")
    sys.exit(bool(fel))


def miljo() -> list[str]:
    """Miljön i chroot. Proxyn och dess certifikat gäller bara under bygget."""
    ut = ["HOME=/root", "TERM=dumb", "LC_ALL=C.UTF-8",
          "PATH=/opt/rustc/bin:/usr/bin:/usr/sbin", f"MAKEFLAGS=-j{JOBB}",
          "XORG_PREFIX=/usr",
          "XORG_CONFIG=--prefix=/usr --sysconfdir=/etc --localstatedir=/var --disable-static",
          "LPKG_RECIPES=/usr/src/ai-native-lfs/recipes",
          # Utanför avbilden: källkod, crates och byggkataloger.
          "LPKG_CACHE=/sources/lpkg", "CARGO_HOME=/sources/cargo", "TMPDIR=/sources/tmp"]
    ut += [f"{k}={v}" for k, v in os.environ.items() if k.lower() in ("https_proxy", "http_proxy", "no_proxy")]
    if (LFS / "sources/bygg-ca.crt").exists():
        ut += [f"{k}=/sources/bygg-ca.crt" for k in (
            "SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "GIT_SSL_CAINFO",
            "CARGO_HTTP_CAINFO", "PIP_CERT", "NIX_SSL_CERT_FILE")]
    return ut


def kor(steg) -> None:
    fil = steg["id"].replace("/", "-").replace("#", "-")
    logg = LOGG / f"b-{fil}.log"
    (LFS / "sources/.skript-b").write_text(skript(steg))
    start = time.time()
    with logg.open("w") as f:
        r = subprocess.run(["chroot", str(LFS), "/usr/bin/env", "-i", *miljo(),
                            "/bin/bash", "/sources/.skript-b"],
                           stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    tid = int(time.time() - start)
    if r.returncode:
        print(f"FEL  {steg['id']} ({tid} s), se {logg}", flush=True)
        print("".join(logg.read_text(errors="replace").splitlines(True)[-15:]), flush=True)
        raise SystemExit(1)
    (KLAR / f"b-{fil}").write_text(f"{tid}\n")
    print(f"ok   {steg['id']} ({tid} s)", flush=True)


def main() -> None:
    kmd = sys.argv[1] if len(sys.argv) > 1 else "lista"
    if kmd == "hamta":
        hamta()
    if kmd == "skript":
        print(*(skript(s) for s in STEG if s["id"] == sys.argv[2] or s.get("sida") == sys.argv[2]))
        return
    klar = {s["id"] for s in STEG
            if (KLAR / ("b-" + s["id"].replace("/", "-").replace("#", "-"))).exists()}
    kvar = [s for s in STEG if s["id"] not in klar]
    if kmd == "lista":
        for s in STEG:
            skript(s)
        print(f"{len(STEG) - len(kvar)} klara, {len(kvar)} kvar:", *(s["id"] for s in kvar))
        return
    sist = sys.argv[3] if len(sys.argv) > 3 else None
    for s in kvar:
        kor(s)
        if s["id"] == sist:
            break
    print("KLART", flush=True)


if __name__ == "__main__":
    main()
