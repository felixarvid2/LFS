# Bygglista: från tom disk till AI-native skrivbord

Ordningen nedan följer beroendena. Länkarna går till de stabila böckerna:

- LFS: <https://www.linuxfromscratch.org/lfs/view/stable-systemd/>
- BLFS: <https://www.linuxfromscratch.org/blfs/view/stable-systemd/> (förkortat **BLFS** nedan)
- GLFS: <https://www.linuxfromscratch.org/glfs/view/dev/> (för libglvnd och NVIDIA)

Läs först *errata* och *security advisories* för 13.1.

**Allt du bygger för hand registreras i `lpkg`**, så att recepten kan bero på det:
```bash
lpkg adopt <namn> <version>        # t.ex. lpkg adopt make-ca 1.16.1
```

---

## Fas 0 – Förberedelser

**Ingen dualboot.** Disken (512 GB) räcker inte till två system. LFS byggs därför från Pop!_OS, i en **avbildsfil** och inte på en partition. När systemet är byggt blir avbilden ett live-USB-minne. Från det provas systemet på riktig hårdvara, och sedan installeras det över hela disken med ett grafiskt program ([fas 8](#fas-8--installera)). Pop!_OS är kvar och orört tills dess. Hela flödet beskrivs i [installation.md](installation.md). BIOS-uppdateringar bevakar agenten ([vardag.md](vardag.md#firmware)).

1. **USB-minne** på minst 64 GB, gärna USB 3. Det blir live-minnet och sedan räddningsminnet.
2. **Information om hårdvaran** (redan gjort, se [`recipes/linux/lsmod.txt`](../recipes/linux/lsmod.txt)). Görs om från Pop!_OS om hårdvaran byts:
   ```bash
   lspci -nnk > lspci.txt; lsusb > lsusb.txt; lsmod > lsmod.txt
   ```
   Spara `lsmod.txt` som `recipes/linux/lsmod.txt`, så att kernelreceptet bara behåller drivrutiner för din hårdvara.
3. **UEFI-inställningar:**
   - Stäng av **Secure Boot**.
   - Ställ grafikläget på **Hybrid/Optimus**, inte "dGPU only". Om laptopen har MUX-switch ska den stå på hybrid.
4. **Plats på Pop!_OS:** `df -h ~` ska visa minst 200 GB ledigt. Avbildsfilen är gles och växer med bygget. Ta bort det du inte behöver, som `~/.cache/ai-prov` (provbyggen och modellen), `~/.cache/lpkg` och kernelbyggen.
5. **Värdsystemet** ([LFS 2.2](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter02/hostreqs.html)):
   - GCC får vara högst 16.2.0 och Binutils högst 2.47.
   - Kör `version-check.sh` från boken.
   - Installera verktygen för avbilden och minnet: `sudo apt install btrfs-progs dosfstools`.
6. **Avbildsfilen**, i stället för bokens partitionering ([LFS 2.4–2.7](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter02/creatingpartition.html)):

   ```bash
   sudo tools/lfs-avbild.sh skapa ~/lfs.img        # btrfs, 200G gles fil, @ monterad på /mnt/lfs
   export LFS=/mnt/lfs                              # boken, 2.6
   ```

   Skriptet gör samma subvolymer som installationen: `@`, `@home` och `@snapshots`, och i `@` gör det `var/log` och `var/cache`. Efter en omstart av Pop!_OS: `sudo tools/lfs-avbild.sh montera ~/lfs.img`, och sedan bokens chroot-steg igen.

   `/var/log` och `/var/cache` blir egna subvolymer inuti `@`, som `/var/lib/flatpak` och `/nix` senare blir (Flatpak- och Nix-recepten skapar dem). Snapshots av `/` tar inte med dem, och de behöver inga rader i fstab:
   - Journalen låser inte utrymme i varje snapshot. Vid `ai-snapshot rollback` följer loggarna med som de är, så loggarna från tiden före återställningen finns kvar, och det är ofta dem du vill läsa.
   - lpkg:s cache (`/var/cache/lpkg`, källkod och byggda paket, många GB) hålls inte kvar av gamla snapshots, så `lpkg clean` frigör utrymmet direkt.

   Partitionerna på laptopens disk görs av installationen: EFI (1 GiB), swap lika stor som minnet (16 GB, för viloläge till disk, [vila.md](vila.md)) och btrfs med resten. Roten och swap krypteras inte, se [kernel.md](kernel.md) för skälen.

## Fas 1 – LFS 13.1-systemd, kapitel 3–9

Följ boken [kapitel 3–9](https://www.linuxfromscratch.org/lfs/view/stable-systemd/) som den är skriven, med `$LFS` på avbilden. Med 16 trådar fungerar `MAKEFLAGS=-j16` bra.

**Fas 1–7 görs i chroot på Pop!_OS.** systemd körs inte där, så `systemctl enable` fungerar men inte `--now` eller `start`. Recepten och `install-agent.sh` tar hänsyn till det. Det som bara kan provas när systemet kör (grafik, viloläge, agenten mot hårdvaran) provar du från USB-minnet: gör om det med `sudo tools/lfs-avbild.sh usb ~/lfs.img /dev/sdX` och starta det med F12. Avbilden ändras inte av det.

I slutet av kapitel 8, inne i chroot:
```bash
git clone <detta repo> /usr/src/ai-native-lfs        # eller kopiera in det
ln -s /usr/src/ai-native-lfs/lpkg/lpkg.py /usr/bin/lpkg
export LPKG_RECIPES=/usr/src/ai-native-lfs/recipes   # lägg i /etc/profile.d/lpkg.sh
export PATH="$PATH:$HOME/.local/bin"                 # lägg i /etc/profile.d/local-bin.sh: program du installerar åt dig själv
/usr/src/ai-native-lfs/lpkg/adopt-lfs.sh             # registrerar LFS-paketen
```

I kapitel 9 räcker systemd-networkd tills vidare, via kabel eller USB-delning från mobilen. NetworkManager kommer i fas 3.

**Svenska.** Bokens lista över locales saknar svenska (`se_NO` är nordsamiska), och exemplen använder tyskt tangentbord:

| Var i boken | Lägg till eller ändra |
|---|---|
| 8.5 Glibc, där locales installeras | `localedef -i sv_SE -f UTF-8 sv_SE.UTF-8` |
| 9.6 Konsolen, `/etc/vconsole.conf` | `KEYMAP=sv-latin1` (och `FONT=Lat2-Terminus16` om du vill) |
| 9.7 Locale, `/etc/locale.conf` | `LANG=sv_SE.UTF-8`, eller `LANG=en_US.UTF-8` med `LC_TIME=sv_SE.UTF-8` och `LC_PAPER=sv_SE.UTF-8` om du vill ha programmen på engelska men datum och A4 på svenska |
| 9.5 Klockan, `timedatectl` efter första starten | `timedatectl set-timezone Europe/Stockholm` |

Tangentbordet i COSMIC är svenskt från början, även på inloggningsskärmen innan du valt något. Det kommer från `desktop-defaults` (fas 3), se [minne.md](minne.md#tangentbordet). Du ändrar det i COSMIC:s inställningar (Inmatningsenheter, Tangentbord). Agenten får ändra `/etc/locale.conf` och `/etc/vconsole.conf` med servern `changes`.

## Fas 2 – Göra systemet bootbart (LFS kapitel 10, med avvikelser)

| LFS | Gör så här i stället / dessutom |
|---|---|
| 10.2 fstab | **Hoppa över.** `ai-install` skriver den för disken det installerar på: `/`, `/home` och `/.snapshots` som subvolymerna `@`, `@home` och `@snapshots` med `noatime,compress=zstd`, EFI-partitionen med `umask=0077`, och swap. Swap behöver raden: systemd hittar swap-partitionen av sig själv bara när systemd-boot startat systemet, inte GRUB. Utan `pri=` får den negativ prioritet, så zram används först ([minne.md](minne.md)). `noatime` gör att läsningar inte skriver: med snapshots skulle varje läst fil annars kopieras om i metadata. TRIM sköts av btrfs själv (`discard=async` är standard på SSD), så `fstrim.timer` behövs inte |
| 10.3 Linux | **`lpkg install linux-firmware` och `lpkg install linux`** (7.3 med [`recipes/linux/ai-native.config`](../recipes/linux/ai-native.config)), se [kernel.md](kernel.md) |
| 10.4 GRUB | Bygg GRUB som i boken (8.x), men **kör inte `grub-install`** och skriv ingen `grub.cfg`. `ai-install` gör det med systemets egen `grub-install --removable`, som lägger GRUB i `EFI/BOOT/BOOTX64.EFI`. Kernelsökvägen blir `/@/boot/vmlinuz-ai`, som alltid pekar på den installerade kerneln, och raden `root=PARTUUID=<rot-PARTUUID> rootwait rootflags=subvol=@ ro`. Kerneln förstår inte `root=UUID=` utan initramfs. Se [kernel.md](kernel.md#grub-med-btrfs) |

**Första starten, från USB-minnet.** Gör minnet och starta det (F12 vid start, välj USB-minnet):

```bash
sudo tools/lfs-avbild.sh usb ~/lfs.img /dev/sdX      # lsblk visar namnet; allt på minnet raderas
```

Logga in som `live` med lösenordet `live`. Skrivbordet kommer i fas 6, så än så länge är det konsolen. Kontrollera wifi, ljud och kernelns loggar ([att-prova.md](att-prova.md#b1-start-och-filsystem)). Nu bootar systemet med AMD-grafiken. NVIDIA-kortet används inte än. Tillbaka till Pop!_OS: ta ut minnet och starta om.

## Fas 3 – BLFS-bas

Registrera varje paket med `lpkg adopt` efter installationen. Använd namnet i BLFS-sidans rubrik, utan version och i små bokstäver (`lpkg adopt libsoup 3.6.6`, `lpkg adopt freetype 2.14.3`). Säkerhetskollen jämför de namnen med LFS- och BLFS-redaktörernas meddelanden, och känner också igen vanliga varianter som `libsoup3`, `freetype2` och `udisks2`.

**Bygg de rättade versionerna direkt.** Länkarna går till den stabila boken, som inte ändras efter utgåvan. Sedan dess har många av paketen fått säkerhetsrättningar: 2026-12-25 gällde det 31 av de 188 som listan länkar till, bland dem Brotli (kritisk), cURL, Git, libxml2, Bubblewrap, GStreamer och Xwayland. Kör det här på datorn du bygger från, innan du börjar på en fas:

```bash
python3 tools/blfs-sakerhet.py --fas 3
```

Det hämtar redaktörernas säkerhetsmeddelanden och skriver vilka paket i fasen som ska byggas från [utvecklingsboken](https://www.linuxfromscratch.org/blfs/view/systemd/) i stället, med adress och lägsta version. Följ den sidans kommandon och beroenden, men behåll ändringarna som står här. På det färdiga systemet gör `ai-advisories` samma koll varje dag. make-ca står alltid med: det räcker att köra `make-ca -g`, som hämtar Mozillas senaste certifikat.

0. **Skalets startfiler:** [The Bash Shell Startup Files](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/profile.html), med filerna för användaren i `/etc/skel`. I `/etc/profile.d/i18n.sh` byter du `if [[ "$TERM" = linux ]]` mot `if [[ "$TERM" = linux && $- = *i* ]]`: COSMIC läser in profilen med `TERM=linux`, och får annars `LANG=C.UTF-8` och engelska program fast `/etc/locale.conf` säger svenska. Bokens `/etc/profile` från kapitel 9 läser inte `/etc/profile.d`, så utan den här sidan får du varken Rust (`rustc.sh`), `LPKG_RECIPES` (`lpkg.sh`) eller Nix i sökvägen när du loggar in.
1. **Certifikat:** [libtasn1](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libtasn1.html), [p11-kit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/p11-kit.html), [make-ca](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/make-ca.html). Slå på den veckovisa uppdateringen av certifikaten: `systemctl enable update-pki.timer`
2. **Byggverktyg och gemensamma bibliotek.** Många paket längre fram stannar utan dem, så bygg dem först, i den här ordningen:
   - Python-modulerna [docutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html) (man-sidor till GLib, BlueZ och fler), [Mako](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html) och [PyYAML](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html) (Mesa)
   - [libxml2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libxml2.html), [docbook-xml](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/docbook.html), [docbook-xsl-nons](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/docbook-xsl.html) och [libxslt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libxslt.html). Ta bort `-D icu=enabled` ur libxml2:s `meson setup`, eftersom ICU inte byggs här.
   - [libunistring](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libunistring.html), [libidn2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libidn2.html), [libpsl](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libpsl.html), [nghttp2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/nghttp2.html), [libuv](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libuv.html), [libarchive](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libarchive.html), [cURL](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/curl.html) och [CMake](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/cmake.html). CMake:s `--system-libs` använder de fyra före den.
   - [popt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/popt.html), [json-c](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/json-c.html), [LZO](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lzo.html), [libpng](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libpng.html), [NASM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/nasm.html), [libjpeg-turbo](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libjpeg.html), [libusb](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libusb.html), [libgpg-error](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libgpg-error.html), [libgcrypt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libgcrypt.html), [duktape](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/duktape.html) och [Lua](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lua.html)
3. **PAM:** [Linux-PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/linux-pam.html), följt av ombyggnad av [Shadow](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/shadow.html), [libcap med PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/libcap.html) (kör `make -C pam_cap FORCELINKPAM=yes`, annars kan systemd inte ladda modulen: "undefined symbol: pam_get_item") och systemd, enligt anvisningarna på PAM-sidan.
   - **Kryptering och TPM2 först**, innan systemd byggs om. systemd tar bara med det som finns när den byggs, och utan dem saknas `systemd-cryptsetup`, `/etc/crypttab` och `systemd-cryptenroll --tpm2` utan att något säger till:
     - [libaio](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libaio.html), [LVM2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/lvm2.html) och [cryptsetup](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/cryptsetup.html). cryptsetup behövs även om du inte krypterar systemdisken: UDisks (fas 6) byggs inte utan den, och den öppnar krypterade USB-minnen och säkerhetskopiediskar.
     - **`lpkg install tpm2-tss`** ([tpm2-tss](https://github.com/tpm2-software/tpm2-tss), receptet bygger bara de bibliotek systemd använder och skapar gruppen `tss` för `/dev/tpmrm0`). Den finns bara som valfritt beroende på [BLFS systemd-sidan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/systemd.html). Annars saknar systemd TPM2-stöd och `systemd-creds` kan inte binda agentens hemligheter till laptopens TPM, trots att kerneln har drivrutinen (`TCG_CRB` i `hardware.config`).
   - Kontrollera efteråt med `systemd-creds has-tpm2`.
   - **Byt `-D sysusers=false` mot `-D sysusers=true`** i systemds `meson setup`. Boken stänger av `systemd-sysusers` eftersom LFS skapar sina användare för hand, men agenten (`install-agent.sh`), cosmic-greeter och flatpak skapar sina systemanvändare med filer i `/usr/lib/sysusers.d`, som de flesta paket uppströms gör. Utan programmet stannar de med "systemd-sysusers is missing". Befintliga användare och grupper lämnas orörda. Kontrollera med `systemd-sysusers --version`.
4. **Administration:** [Sudo](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/sudo.html), [OpenSSH](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/openssh.html), [Nano](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/nano.html)
5. **Nätverksverktyg:** [Wget](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wget.html), [Git](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/git.html) (lägg till `NO_RUST=1` både på `make`-raden och på installationsraden: annars bygger Git delar i Rust, och rustc kommer först i fas 5), [libnl](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libnl.html)
6. **Behörigheter:** [GLib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/glib2.html) (med GObject Introspection, som sidan visar), [libgudev](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libgudev.html), [Polkit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/polkit.html), [PyGObject](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html). PyGObject behövs av power-profiles-daemon. Bygg den med `-D pycairo=disabled`, eftersom Cairo kommer först i fas 6 och power-profiles-daemon inte behöver den.
   - Bygg också [Vala](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/vala.html) direkt efter GLib, med `--disable-valadoc` i `configure` (valadoc kräver Graphviz). Flera senare paket skapar Vala-bindningar som standard och stannar utan `vapigen`: libical, GeoClue, AccountsService, libsecret och Gcr. Med Vala fungerar deras BLFS-kommandon som de står.
7. **Wifi och nätverk:** [wpa_supplicant](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wpa_supplicant.html), [iw](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/iw.html), [libndp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libndp.html), [Nettle](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/nettle.html), [GnuTLS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gnutls.html), [S-Lang](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/slang.html), [newt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/newt.html) (för `nmtui`, bra att ha om skrivbordet inte startar) och [NetworkManager](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/networkmanager.html).
   - **Lägg till `CONFIG_SAE=y` i wpa_supplicants `.config`.** BLFS har inte med raden, och utan den går det inte att ansluta till nät som bara har WPA3 (även *Trådlöst nät* i Nätlabb behöver den). Kontrollera med `strings /usr/sbin/wpa_supplicant | grep -c '^SAE: '`, som ska ge mer än 1.
   - Lägg till `-D crypto=gnutls` i NetworkManagers `meson setup`. Standard är NSS, som annars bara behövs för NetworkManager.
   - `systemctl enable NetworkManager`, och stäng sedan av systemd-networkd (`systemctl disable systemd-networkd`).
   - **`lpkg install wireless-regdb`**, efter iw. Det är ländernas regler för wifi, och varken LFS, BLFS eller linux-firmware har dem. Utan dem gäller kernelns världsregler, med lägre effekt på 5 GHz och kanaler där datorn bara får lyssna. Landet tas från tidszonen, se [kernel.md](kernel.md#wifi-landets-regler).
8. **Diskar:** [btrfs-progs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/btrfs-progs.html), [dosfstools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/dosfstools.html), [efivar](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efivar.html), [efibootmgr](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efibootmgr.html), [gptfdisk](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gptfdisk.html), [smartmontools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/smartmontools.html). cryptsetup byggdes i steg 3.
9. **Brandvägg:** `lpkg install nftables` (med libmnl och libnftnl). Det är inte BLFS:s iptables, som byggs utan nftables. Regeluppsättningen släpper inte in något som datorn inte bett om, se [brandvagg.md](brandvagg.md)
10. **Sandlådor:** [libseccomp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libseccomp.html), [Bubblewrap](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bubblewrap.html)
11. **Hårdvara och ström:** [hwdata](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/hwdata.html), [pciutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pciutils.html), [usbutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/usbutils.html), [lm-sensors](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lm-sensors.html), [UPower](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/upower.html), [power-profiles-daemon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/power-profiles-daemon.html), [acpid](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/acpid.html), [libical](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libical.html), [BlueZ](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bluez.html). Slå på tjänsterna: `systemctl enable power-profiles-daemon bluetooth`. Energiprofilerna i COSMIC:s panel och agentens `set_power_profile` kräver power-profiles-daemon
12. **Minne och standardinställningar:** `lpkg install desktop-defaults`. Det ger zram-swap, systemd-oomd med Fedoras inställningar, `vm.max_map_count` för spel, svenskt tangentbord i COSMIC och en räddningskernel i GRUB-menyn, se [minne.md](minne.md) och [kernel.md](kernel.md#räddningskerneln). Vill du ha en annan layout: `sudo XKB_LAYOUT=us lpkg install desktop-defaults`. zstd för zram kräver kerneln från `recipes/linux` med den senaste `ai-native.config`
13. **Valfritt, viloläge till disk** när resten fungerar: `resume=PARTUUID=…` i `grub.cfg`, se [vila.md](vila.md).

## Fas 4 – Grafik: AMD för skärmen, NVIDIA för offload

Detaljerna finns i [nvidia-hybrid.md](nvidia-hybrid.md).

1. **Typsnittsbibliotek**, som Xorg-biblioteken behöver: [FreeType](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/freetype2.html), [HarfBuzz](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/harfbuzz.html) (utan bokens `-D graphite2=enabled`: Graphite2 byggs inte, och upstream har den avstängd), FreeType igen (som FreeType-sidan säger) och [Fontconfig](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/fontconfig.html). libpng från fas 3 måste finnas när FreeType byggs, annars ritas inga färg-emoji.
2. **Xorg-bibliotek** (behövs för libglvnd:s libGL/libGLX): följ [introduktionen till Xorg-7](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorg7.html) och bygg sedan [util-macros](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/util-macros.html), [xorgproto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorgproto.html), [libXau](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXau.html), [libXdmcp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXdmcp.html), [xcb-proto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xcb-proto.html), [libxcb](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libxcb.html) och [Xorg Libraries](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7lib.html). Registrera dem som `xorgproto` och `xorg-libs`. Bygg sedan [xkeyboard-config](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xkeyboard-config.html): utan den kan libxkbcommon inte göra någon tangentbordslayout, och COSMIC får inget tangentbord.
3. **`lpkg install libglvnd`**. Det här **måste** ske före Mesa.
4. **Förutsättningar för Mesa:** [Pixman](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pixman.html), [Libdrm](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libdrm.html), [Wayland](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland.html), [Wayland-Protocols](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland-protocols.html), [libxkbcommon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libxkbcommon.html), [LLVM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/llvm.html), [SPIRV-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-headers.html), [SPIRV-Tools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-tools.html), [glslang](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/glslang.html), [Vulkan-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-headers.html) och [Vulkan-Loader](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-loader.html)
   - **[libva](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/libva.html)** också, före Mesa. Då bygger Mesa VA-API-drivrutinen `radeonsi_drv_video.so`, så att AMD-grafiken avkodar video i stället för processorn. Det sparar mycket batteri med video i Firefox. libva och Mesa beror på varandra: bygg libva först, Mesa sedan, och bygg om libva efter Mesa, som BLFS-sidorna säger.
5. **[Mesa](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/mesa.html)** enligt BLFS, med två ändringar i `meson setup`:
   - Byt `-D gallium-drivers=auto -D vulkan-drivers=auto` mot `-D gallium-drivers=radeonsi,llvmpipe,zink -D vulkan-drivers=amd,swrast`. `auto` tar med Intel- och nouveau-drivrutinerna, som behöver paket som inte finns här (libclc, SPIRV-LLVM-Translator, Rust och bindgen). AMD-grafiken använder radeonsi och RADV, och NVIDIA har sin egen drivrutin.
   - Lägg till `-D glvnd=enabled`. Då installerar Mesa `libEGL_mesa` och `libGLX_mesa` bakom libglvnd, i stället för egna libGL och libEGL. BLFS-redaktörerna supportar inte det här, men GLFS beskriver det i avsnittet "About OpenGL" på [libglvnd-sidan](https://www.linuxfromscratch.org/glfs/view/dev/core/libglvnd.html).
6. **[Xwayland](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xwayland.html)**, för X11-program som Steam. Bygg först [libepoxy](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libepoxy.html), [libxcvt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libxcvt.html), font-util från [Xorg Fonts](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7font.html), [xbitmaps](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xbitmaps.html), [xcb-util](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xcb-util.html) och [Xorg Applications](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7app.html). Xwayland behöver `xkbcomp` från Xorg Applications när den körs, annars får X11-program inget tangentbord. Bygger du 24.1: lägg till `-D secure-rpc=false` i `meson setup`, annars kräver den libtirpc, eftersom glibc inte längre har `rpc/rpc.h`. Från 26.1 finns varken flaggan eller beroendet.
7. **`lpkg install nvidia-open nvidia-utils switcheroo-control gpu-mode`**. `gpu-mode` ger valet mellan Hybrid, Bara AMD och NVIDIA. Låt det stå på Hybrid tills allt annat fungerar, se [Grafiklägen](nvidia-hybrid.md#grafiklägen). Lägg till `lpkg install mesa-demos vulkan-tools` för `glxinfo`, `vulkaninfo` och `vkcube`, som visar vilket kort som ritar.
8. Gör om USB-minnet, starta det och **verifiera** enligt [nvidia-hybrid.md](nvidia-hybrid.md#verifiera).

## Fas 5 – AI-agenten

1. [libssh2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libssh2.html) och **[Rustc](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/rust.html)** (behövs för goose och senare Firefox). Boken ställer in Cargo på systemets libssh2, så utan den stannar bygget
2. **goose:**
   - Kör `lpkg install goose`.
3. **Installera agenten:**
   - Kör `system/install-agent.sh` (i chroot: enheterna slås på, och hemligheten görs vid första starten).
   - API-nyckeln (`ai-set-key`) och `systemctl enable --now ai-goose` gör du på det installerade systemet ([fas 8](#fas-8--installera)). Nyckeln binds till maskinens TPM och följer inte med en kopia. Vill du prova agenten på USB-minnet: kör dem där.

   Detaljer finns i [agent.md](agent.md).
4. **Valfritt, den lokala modellen** som reserv när nätet ligger nere. Kräver Vulkan och SPIRV-Headers från fas 4 och CMake från fas 3:
   - Kör `lpkg install shaderc llama-cpp`.
   - Kör `sudo ai-local fetch` (5,7 GB) och prova med `sudo ai-local on`.

   Se [agent.md](agent.md#lokal-modell).

## Fas 6 – Skrivbord: COSMIC på Wayland

[COSMIC](https://github.com/pop-os/cosmic-epoch) är System76:s skrivbord, skrivet i Rust. Det finns inte i BLFS. Komponenterna byggs med lpkg från recept som genereras ur cosmic-epoch, där varje komponent är låst till en exakt commit (se [cosmic.md](cosmic.md)). BLFS behövs för biblioteken under.

1. **Ljud:** [alsa-lib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-lib.html), [alsa-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-utils.html), [SBC](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/sbc.html), [v4l-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/v4l-utils.html), [PipeWire](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/pipewire.html), [WirePlumber](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/wireplumber.html)
   - **SBC och BlueZ (fas 3) före PipeWire.** Utan SBC bygger PipeWire inget Bluetooth-ljud alls, och trådlösa hörlurar syns inte. Kontrollera i meson-sammanfattningen att `Bluetooth audio` är `YES`.
   - **Slå på ljudet för alla användare**, som WirePlumber-sidan säger. Annars är det tyst, även på live-USB:n:
     ```bash
     systemctl enable --global pipewire.socket pipewire-pulse.socket wireplumber
     ```
     LFS kör `systemctl preset-all` bara för systemets enheter, så användarenheter slås aldrig på av sig själva.
   - [fdk-aac](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/fdk-aac.html) före PipeWire om du vill ha AAC, som AirPods och många andra hörlurar låter bättre med. Annars blir det SBC.
2. **Typsnitt och muspekare:** **`lpkg install desktop-fonts noto-emoji adwaita-cursors`**. Utan `adwaita-cursors` är pekaren samma pil överallt, även över text och fönsterkanter. COSMIC använder Open Sans och Noto Sans Mono som standard, DejaVu behövs av libcupsfilters i steg 11, och Noto Sans och Noto Serif är för dokument och webbsidor. [BLFS-sidan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/TTF-and-OTF-fonts.html) har bara länkar till typsnitten, så receptet låser filerna. FreeType och Fontconfig byggdes i fas 4. Utan `noto-emoji` blir emoji tomma rutor.
3. **Inmatning och session:** [seatd](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/seatd.html), [mtdev](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/mtdev.html), libevdev och libinput från [Xorg Input Drivers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7driver.html), [libei](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libei.html). libdisplay-info byggs med `lpkg install libdisplay-info` i stället för från BLFS: bokens 0.4.0 är för ny för cosmic-comp, som stannar med "required version is < 0.4.0"
4. **Gemensamma skrivbordsbibliotek**, som flera av stegen nedan behöver:
   - [glib-networking](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/glib-networking.html) (lägg till `-D gnome_proxy=disabled`, annars kräver den gsettings-desktop-schemas), [libsoup3](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libsoup3.html) och [JSON-GLib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/json-glib.html) (GeoClue, gvfs, AppStream)
   - [hicolor-icon-theme](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/hicolor-icon-theme.html): utan dess `index.theme` hittar inget program sin ikon, och dockan visar grå kugghjul
   - [shared-mime-info](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/shared-mime-info.html), [FriBidi](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/fribidi.html), [Cairo](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/cairo.html) och [Pango](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/pango.html)
   - [gdk-pixbuf](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/gdk-pixbuf.html), [Little CMS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lcms2.html), [glycin](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/glycin.html) och gdk-pixbuf igen. Lägg till `-D loaders=glycin-image-rs,glycin-svg -D vapi=false` i glycins `meson setup`: standardlistan tar med läsare för HEIF och JPEG XL, som kräver libheif och libjxl, och Vala-bindningarna kräver GTK-4. **Glöm inte ombygget.** BLFS bygger gdk-pixbuf utan egna PNG- och JPEG-läsare och låter glycin läsa bilderna. Utan glycin läser gdk-pixbuf inga bilder alls: Flatpak-program får inga ikoner, och portalen och notiserna klarar inga ikoner. För SVG-ikoner vill glycin ha [librsvg](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/librsvg.html), som behöver [cargo-c](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/cargo-c.html): bygg dem före glycin.
   - [FUSE](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/fuse.html) (xdg-desktop-portal och Flatpak)
5. **Media:** [dav1d](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/dav1d.html), [gstreamer](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gstreamer10.html), [gst-plugins-base](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-base.html), [gst-plugins-good](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-good.html). GStreamer behövs av cosmic-player, dav1d av bland andra cosmic-greeter (AVIF-bakgrunder). För vanlig video också [FFmpeg](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/ffmpeg.html), [gst-libav](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-libav.html) och [gst-plugins-bad](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-bad.html): Firefox använder FFmpeg för H.264 och för hårdvaruavkodning med VA-API, och cosmic-player får H.264 och AAC genom gst-libav och VA-API genom gst-plugins-bad. Bygg FFmpeg efter libva (fas 4), så tar den med VA-API av sig själv. Pango (steg 4) före gst-plugins-base ger undertexter i cosmic-player, och libsoup3 före gst-plugins-good ger strömmar över HTTP. BLFS-sidan slår på många valfria bibliotek: ta bort `--enable-…` för dem du hoppar över.
6. **Skrivbordstjänster:** [libnotify](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libnotify.html) (`notify-send`, för agentens notiser; lägg till `-D tests=false`, annars kräver den GTK-4), [AccountsService](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/accountsservice.html) (byt `-D admin_group=adm` mot `-D admin_group=wheel` och hoppa över bokens `40-adm.rules`: administratörerna är `wheel` här, som i sudo och polkit), [GeoClue](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/geoclue2.html) (med `-D 3g-source=false -D cdma-source=false -D modem-gps-source=false` tillagt, annars kräver den ModemManager), [libsecret](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/libsecret.html), [libassuan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libassuan.html), [libksba](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libksba.html), [npth](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/npth.html) och [GnuPG](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gnupg.html) med `--disable-ldap` (Gcr letar efter `gpg` när den konfigureras, och Flatpak behöver den senare), [Gcr-3](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gcr.html) (med `-D gtk=false` tillagt, annars kräver den GTK-3, och kör före `meson setup`: `sed -i '/gtk-update-icon-cache/d' meson_post_install.py`, annars stannar installationen på ett program som hör till GTK), [gnome-keyring](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gnome-keyring.html), [iso-codes](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/iso-codes.html) och [desktop-file-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/desktop-file-utils.html)
   - **Öppna länkar och filer:** [xdg-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/xsoft/xdg-utils.html) ger `xdg-open`. Startprogrammet öppnar filer och webbsidor med det, Programbutiken sina länkar, och många program sin inloggning i webbläsaren. Utan det händer ingenting när du klickar. Bygg först [xmlto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/xmlto.html) och [Lynx](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/lynx.html), som det kräver för att byggas. Lynx är också en webbläsare för konsolen.
   - **Mapparna i hemkatalogen:** [xdg-user-dirs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/xdg-user-dirs.html) skapar Hämtningar, Bilder, Dokument och de andra, på ditt språk, och talar om för programmen var de ligger. Slå på det för alla användare. Paketets egen autostart hoppar över sig själv under systemd:
     ```bash
     systemctl enable --global xdg-user-dirs
     ```
   - [ModemManager](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/ModemManager.html) bara om datorn har ett mobilmodem (Legion 5 har inget). Bygg då om NetworkManager utan `-D modem_manager=false` och GeoClue utan de tre flaggorna ovan.
   - **USB-minnen och nätverksdiskar i filhanteraren.** Stowfold hittar och monterar USB-minnen genom UDisks. cosmic-files gör det genom GIO, som behöver både gvfs och UDisks, och öppnar även `sftp://` och telefoner. Bygg [keyutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/keyutils.html), [libatasmart](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libatasmart.html), [Pygments](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html#pygments) (för libbytesize; kräver [hatchling](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-dependencies.html#hatchling) och dess beroenden), [libbytesize](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libbytesize.html), [libnvme](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libnvme.html), [libblockdev](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libblockdev.html), [UDisks](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/udisks2.html), [Gcr-4](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gcr4.html) och [gvfs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gvfs.html).
     - Gcr-4: lägg till `-D gtk4=false`, annars kräver den GTK-4. gvfs behöver bara biblioteken utan GTK.
     - libblockdev: använd bokens `configure`-rad. Den hoppar över LVM-verktygen men behåller krypto och mdraid, som UDisks kräver.
     - gvfs: bygg först [gsettings-desktop-schemas](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gsettings-desktop-schemas.html), som den kräver. Lägg till `-D cdda=false` (ingen cd-läsare). Ta bort `-D fuse=false`, eftersom FUSE byggdes i steg 4. Då ser program utan GIO de monterade diskarna under `/run/user/$UID/gvfs`. `-D dnssd=false` kan tas bort efter Avahi (steg 11). SFTP-adresser (`sftp://…`) fungerar med OpenSSH från fas 3.
     - Android-telefoner: kör `lpkg install libmtp` före gvfs och ta bort `-D mtp=false`. libmtp finns inte i BLFS. Dess udev-regler ger den inloggade användaren tillgång till telefonen.
     - Polkit-reglerna som följer med UDisks låter den inloggade användaren montera USB-minnen utan lösenord. Säkerhetskopiedisken (etikett `ai-backup`) monteras inte av skrivbordet, se [agent.md](agent.md#säkerhetskopior).
7. **Portaler:** [xdg-desktop-portal](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xdg-desktop-portal.html), [libportal](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libportal.html). Portalen för COSMIC (`xdg-desktop-portal-cosmic`) byggs i nästa steg.
8. **COSMIC:** kontrollera först att LLVM från fas 4 byggdes med Clang, som BLFS-sidan gör som standard: cosmic-greeter behöver `libclang.so` för att generera sina PAM-bindningar. Kör sedan `tools/cosmic/install-all.sh` som root. Skriptet tar först en snapshot av `/`. Sedan bygger det `just` och `greetd`, alla komponenter i `cosmic-desktop` och sist de egna programmen: Stowfold, `ai-terminal`, Kladd med svenska och engelska ordlistor (`hunspell-dicts`) och skrivbordsprogrammen (`lfs-programs`, med `leptonica` och `tesseract`). De sista kräver alsa-lib (steg 1), dav1d (steg 5) och CMake (fas 3). Det tar några timmar: ungefär 25 Rust-byggen som hämtar sina crates från crates.io. Kör om skriptet efter ett fel, så hoppas färdiga paket över.
9. **Inloggning:** `systemctl enable cosmic-greeter`. Det ger greetd med COSMIC:s inloggningsskärm som `display-manager.service`. Starta om.
10. **Program:**
   - **Stowfold** (filhanterare) och **`ai-terminal`** (terminal) är egna program från egna repon. De installeras av `install-all.sh`, eller separat med `lpkg install stowfold ai-terminal`, och används i stället för COSMIC:s, se [cosmic.md](cosmic.md#filhanteraren-och-terminalen). Stowfold använder också flera program när de finns: `git`, `bsdtar` (libarchive) för 7z, `pdftoppm` (Poppler, steg 11) för miniatyrer av PDF, och [FFmpeg](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/ffmpeg.html) för miniatyrer av film.
   - **Kladd**, din egen texteditor för text, Markdown, Word, OpenDocument, PDF, PowerPoint, Excel och kod, med anteckningar i en mapp (Ctrl+Skift+A). Den installeras av `install-all.sh`, eller separat med `lpkg install kladd`. Systemagenten kan arbeta i Kladd när du har slagit på den i *Inställningar → AI-assistent*, se [agent.md](agent.md). Receptet är låst till v2.31.0, och för att uppgradera ändrar du version och commit i `recipes/kladd/recipe.toml`. Kladd blir **standardprogram** för text, Markdown, kod, Word, OpenDocument, Excel, PDF och CSV, men inte för webbsidor. Det styrs av `/etc/xdg/mimeapps.list`, som går före COSMIC:s egna förval. Ditt eget val i COSMIC:s inställningar går i sin tur före den filen. Kladd behöver alsa-lib (steg 1) för att bygga. Den använder också flera program när de finns:
     - `git` för Git-panelen
     - CUPS (`lp`) för utskrift
     - LibreOffice för ovanliga format som `.doc` och `.ppt`. Enklast som Flatpak efter steg 12, med ett litet omslag så att Kladd hittar `soffice`:
       ```bash
       flatpak install flathub org.libreoffice.LibreOffice
       printf '#!/bin/sh\nexec flatpak run --filesystem=/tmp --command=soffice org.libreoffice.LibreOffice "$@"\n' | sudo tee /usr/local/bin/soffice
       sudo chmod 755 /usr/local/bin/soffice
       ```
       `--filesystem=/tmp` behövs eftersom Kladd lägger konverteringen i `/tmp`, och sandlådan annars har en egen.
     - Hunspell-ordlistor i `/usr/share/hunspell` för stavningskontroll. Svenska och amerikansk engelska kommer med `hunspell-dicts`, som `install-all.sh` installerar. Andra språk: lägg `.dic`- och `.aff`-filerna från [LibreOffices ordlistor](https://github.com/LibreOffice/dictionaries) i samma katalog
   - **Firefox:** använd Mozillas egen Flatpak, `flatpak install flathub org.mozilla.firefox` efter steg 12. Firefox får säkerhetsrättningar ofta, ibland flera gånger i månaden, och Flatpaken uppdateras utan ombygge. Högerklicka på Firefox i dockan när det körs och välj att fästa det.
     - Om du hellre bygger [Firefox](https://www.linuxfromscratch.org/blfs/view/stable-systemd/xsoft/firefox.html) själv tar det några timmar varje gång. Utöver Rust, LLVM med Clang, [Node.js](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/nodejs.html) och [cbindgen](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/cbindgen.html) kräver den [GTK-3](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/gtk3.html) (med at-spi2-core och libepoxy), [PulseAudio](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/pulseaudio.html) med libsndfile (libpulse, som går via PipeWire), [startup-notification](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/startup-notification.html), libnotify och libarchive.
   - **E-post:** Thunderbird som Flatpak, `flatpak install flathub org.mozilla.Thunderbird`, av samma skäl som Firefox.
   - COSMIC har bildvisare och mediaspelare, och egen terminal, filhanterare och texteditor som reserv.

11. **Utskrift:**
    - [libdaemon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libdaemon.html) och [Avahi](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/avahi.html), med `--disable-gtk3` tillagt i `configure`, annars stannar den på att GTK-3 saknas. Avahi behövs för att hitta skrivare på nätet. GnuTLS och libusb, som CUPS behöver, byggdes i fas 3.
    - [CUPS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups.html), med användaren `lp` och gruppen `lpadmin` som sidan beskriver. Lägg dig själv i `lpadmin`.
    - Bildbiblioteken först, annars skrivs inga JPEG- eller PNG-bilder ut: [LibTIFF](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/tiff.html), [libexif](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libexif.html), [OpenJPEG](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/openjpeg2.html) och [Brotli](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/brotli.html). libjpeg-turbo och libpng byggdes i fas 3.
    - Filtren: [Qpdf](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/qpdf.html), [Poppler](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/poppler.html), [pdfio](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pdfio.html), [MuPDF](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/mupdf.html), [ghostscript](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/gs.html) (efter CUPS, för dess `cups`-enhet), [libcupsfilters](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/libcupsfilters.html), [libppd](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/libppd.html), [cups-filters](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups-filters.html) och [cups-browsed](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups-browsed.html). libcupsfilters: lägg till `--without-jpegxl` i `configure`, annars kräver den libjxl. Den bygger inte heller utan DejaVu-typsnitten.
      - Poppler: lägg till `-D ENABLE_QT6=OFF -D ENABLE_BOOST=OFF -D ENABLE_NSS3=OFF -D ENABLE_GPGME=OFF` i `cmake`, annars stannar den på paket som inte finns här.
      - MuPDF: kör `make` (både bygget och installationen) med `HAVE_GLUT=no` tillagt. Då byggs inte `mupdf-gl`, som behöver freeglut, och filtren behöver bara `mutool`.
      - ghostscript: kör bokens `rm -rf` av de medföljande biblioteken bara när de systembibliotek som ersätter dem finns, vilket de gör efter stegen ovan.
    - `systemctl enable cups avahi-daemon`. Skrivare på nätet hittas med mDNS, så brandväggen måste släppa in svaren: `install -m 644 /usr/share/doc/nftables/ai-examples/mdns.nft /etc/nftables.d/` och `systemctl reload nftables` (se [brandvagg.md](brandvagg.md)).
    - De flesta skrivare från de senaste tio åren klarar IPP Everywhere och behöver ingen drivrutin: `lpadmin -p NAMN -E -v ipp://ADRESS/ipp/print -m everywhere`, eller lägg till dem i COSMIC:s inställningar. Äldre skrivare kan behöva [Gutenprint](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/gutenprint.html).
    - Agenten ser skrivarna och kön via `printers` och säger till när en skrivare har stannat (se [agent.md](agent.md#hälsokollen)).
    - **Skanner** (valfritt): Dokumentskanner som Flatpak efter steg 12, `flatpak install flathub org.gnome.SimpleScan`. Den har SANE, sane-airscan och HP:s hpaio inbyggda och hittar skannrar på nätet genom Avahi ovan, så de flesta nätverksskrivare med skanner fungerar utan något mer. En USB-skanner behöver dessutom [SANE](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/sane.html) från BLFS på värden, för dess udev-regler som ger dig tillgång till enheten.

12. **Flatpak och Flathub** för program som inte byggs här, som Steam, Discord och Spotify. Bygg först GPGME, AppStream och xdg-dbus-proxy från BLFS, se [flatpak.md](flatpak.md#installera). FUSE, libarchive, JSON-GLib och gdk-pixbuf finns redan. Kör sedan `lpkg install pyparsing libostree flatpak`. Flathub är tillagt från början, och `/var/lib/flatpak` blir en egen subvolym utanför snapshots. Kör sist `tools/cosmic/install-all.sh` igen: då byggs också Programbutiken (`ai-store`). Se [flatpak.md](flatpak.md).

13. **distrobox och Nix** (valfritt), för program från andra distributioners pakethanterare och från nixpkgs. Bygg först [Abseil-cpp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/abseil-cpp.html) och [Protobuf](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/protobuf.html) från BLFS. Kör sedan `lpkg install go conmon crun passt catatonit netavark podman distrobox` och `lpkg install nix`. Podman körs utan root. `/nix` och varje användares `~/.local/share/containers` blir egna subvolymer utanför snapshots. Se [containrar.md](containrar.md).

## Fas 7 – AI i skrivbordet

Klart:

- `ai` i terminalen, som installeras av `install-agent.sh`. Lägg till din användare med `usermod -aG ai-users <användare>`, se [agent.md](agent.md#fråga-agenten-ai-och-startprogrammet).
- Startprogrammet `ai-launcher` (Super och Alt+Tab): program, fönster, inställningar, filer och agenten i en sökning, i stället för COSMIC Launcher. `install-all.sh` bygger det, se [agent.md](agent.md#startprogrammet).
- MCP-servern `packages`: agenten kan se installerade paket, ändrade filer, paket som behöver byggas om och nya recept, se [agent.md](agent.md#mcp-servern-packages).
- MCP-servern `network`: NetworkManagers status, enheter, anslutningar och wifi, utan lösenord, se [agent.md](agent.md#mcp-servern-network).
- MCP-servern `hardware`: drivrutiner, grafikkortens strömläge, temperaturer, batteri, radio och strömprofil, se [agent.md](agent.md#mcp-servern-hardware).
- MCP-servern `snapshot` och kommandot `ai-snapshot`: btrfs-snapshots av `/`. Agenten får skapa snapshots via en root-hjälpare som frågar polkit. Ta bort och rulla tillbaka kan bara du, se [agent.md](agent.md#snapshots).
- MCP-servern `actions`: agenten kan starta om tjänster och ansluta eller koppla från sparade nätverk. polkit-regeln säger ja till just det och nej till allt annat, se [agent.md](agent.md#mcp-servern-actions).
- Godkännanden: `ai` frågar både i terminalen och i en notis med knappar. Ett svar med `a` eller *Always allow* ger ett stående godkännande, och listan sköter du med `ai-approvals`, se [agent.md](agent.md#stående-godkännanden).
- lpkg tar en snapshot före varje `install` och `remove`, se [lpkg.md](lpkg.md#snapshot-före-ändringar).
- Säkerhetskopior: en snapshot av `/home` varje timme, och kopior av `/` och `/home` till en krypterad USB-disk med etiketten `ai-backup` när den kopplas in, se [agent.md](agent.md#säkerhetskopior). Stowfold visar tidigare versioner av dina filer ur ögonblicksbilderna (`ai-history.socket`), se [agent.md](agent.md#tidigare-versioner-av-dina-filer). Förbered disken direkt: det är det enda som skyddar dina filer om laptopens disk går sönder.
- Appleten i COSMIC-panelen (`cosmic-applet-ai`): samtal med agenten, läget som ikon och knappar för godkännanden. Den installeras av `install-all.sh` och finns i standardpanelen, se [agent.md](agent.md#appleten-i-cosmic-panelen).
- Systempanelen (`ai-monitor`): hälsokollens fynd, program, tjänster och resurser i ett fönster, med *Fråga agenten* på varje fynd. Den ersätter COSMIC Monitor och installeras av `install-all.sh`, se [agent.md](agent.md#systempanelen).
- Agentens logg (`ai-log`): allt agenten har ändrat med vad som skiljer och en knapp som ångrar, vilka verktyg den använt, och vad den får göra utan att fråga. Installeras av `install-all.sh`, se [agent.md](agent.md#agentens-logg).
- Loriner (`loriner`): ett fönster för att låta en AI-modell arbeta i en mapp, med Claude, ChatGPT eller Google via inloggning i webbläsaren, API-nycklar, systemagenten eller den lokala modellen, och för självständiga agenter med egna tider. Installeras av `install-all.sh`, se [agent.md](agent.md#loriner).
- Nätlabb (`natlabb`): rita nät och bygg dem på riktigt i kerneln, med agenten i en panel som ritar, bygger och testar. Installeras av `install-all.sh`. DHCP, routingprotokoll, Open vSwitch, fångst, trådlöst nät och PPPoE behöver recepten `dnsmasq`, `dhclient`, `frr`, `openvswitch`, `tcpdump`, `iperf3`, `hostapd`, `ppp` och `rp-pppoe`, se [natlabb.md](natlabb.md#installera).
- Programbutiken (`ai-store`): program och panel-appletar från Flathub, med *Vad det kommer åt* i klartext och *Fråga agenten* på varje program. Den ersätter COSMIC Store och installeras av `install-all.sh` när Flatpak finns, se [flatpak.md](flatpak.md#programbutiken).
- Skrivbordsprogrammen (`lfs-programs`): skärmbild, bildvisare, urklippshistorik, musikspelare och miniräknare, den sista också i startprogrammet. De installeras av `install-all.sh`, se [cosmic.md](cosmic.md#skrivbordsprogrammen).
- MCP-servern `changes`: agenten kan ändra konfigurationsfiler i `/etc` och installera paket med lpkg. Polkit-regeln `50-ai-changes.rules` säger vilka filer och paket. Root-hjälparen `ai-changesd` tar en snapshot först och sparar varje ändring, så att den kan ångras med `ai-changes undo`. Se [agent.md](agent.md#mcp-servern-changes).
- Hälsokollen `ai-health`: varje timme letar en timer efter trasiga units, full disk, en kernel som kräver omstart, paket som behöver byggas om, snapshots som inte fungerar och krascher. Nya problem ger en notis med knappen *Ask the agent*, och appleten visar dem. Se [agent.md](agent.md#hälsokollen).
- Säkerhetsmeddelanden `ai-advisories`: varje dag hämtas LFS- och BLFS-redaktörernas säkerhetsmeddelanden och jämförs med versionerna i lpkg-databasen, även de LFS-paket som registrerats med `lpkg adopt`. Paket som berörs blir fynd i hälsokollen, och agenten läser meddelandena med `security_advisories`. Se [agent.md](agent.md#säkerhetsmeddelanden).
- Säkerhetsuppdateringar av LFS-paket: recept enligt LFS utvecklingsbok för de paket som säkerhetsmeddelandena träffade i ett nybyggt 13.1 (`openssl`, `expat`, `pcre2`, `util-linux`, `vim`, `xz`, `zlib`, `d-bus`, `libffi`, `patch`, `pkgconf`, och `shadow` enligt BLFS). `lpkg install` ersätter den handbyggda versionen, och lpkg byter ut filer atomärt så att program som använder biblioteken inte kraschar. Se [lpkg.md](lpkg.md#säkerhetsuppdateringar-av-lfs-paket).
- Den lokala modellen: llama.cpp med Vulkan på RTX 5060 (`recipes/shaderc`, `recipes/llama-cpp`), Qwen3.5-9B låst med sha256, `ai-llm.service` i en egen sandlåda och `sudo ai-local on|off` för att byta. Se [agent.md](agent.md#lokal-modell).

## Fas 8 – Installera

Installationen raderar hela disken, Pop!_OS med. Detaljerna står i [installation.md](installation.md).

**Före:**
- Kopiera det du vill ha kvar från Pop!_OS till en extern disk.
- `lpkg install ai-installer` i chroot, om det inte redan är gjort. Det är det grafiska installationsprogrammet, och det byggs mot COSMIC från fas 6.
- Gör ett nytt USB-minne ur avbilden: `sudo tools/lfs-avbild.sh usb ~/lfs.img /dev/sdX`.
- Sätt i laddaren.

**Installera:**
1. Starta från minnet (F12). Du loggas in som `live` i COSMIC, och installationsprogrammet startar.
2. Prova först, så mycket du vill: allt fungerar, och det du gör sparas på minnet. Wifi som du ansluter till följer med till installationen.
3. *Installera*: välj disken (`WD PC SN7100S`, 512 GB), skriv ditt namn, användarnamn och lösenord och datorns namn, kryssa i att disken raderas och tryck på *Radera och installera*. Det tar 10–20 minuter.
4. Ta ut minnet och starta om.

**Efter:**
```bash
sudo ai-set-key
sudo systemctl enable --now ai-goose
```

Förbered sedan backupdisken ([agent.md](agent.md#säkerhetskopior)) och gå igenom [att-prova.md](att-prova.md#b9-installationen). Spara USB-minnet: det är räddningsminnet. Avbildsfilen kan du ta bort när systemet fungerar, eller behålla som mall för ett nytt minne.
