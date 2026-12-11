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

1. **Samla information om hårdvaran** från en live-USB med en vanlig distro på laptopen:
   ```bash
   lspci -nnk > lspci.txt; lsusb > lsusb.txt; lsmod > lsmod.txt
   zcat /proc/config.gz > distro.config 2>/dev/null   # om distron har den
   ```
   Spara `lsmod.txt` som `recipes/linux/lsmod.txt`, så att kernelreceptet bara behåller drivrutiner för din hårdvara.
2. **UEFI-inställningar:**
   - Stäng av **Secure Boot**.
   - Ställ grafikläget på **Hybrid/Optimus**, inte "dGPU only". Om laptopen har MUX-switch ska den stå på hybrid.
3. **Värdsystemet** ([LFS 2.2](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter02/hostreqs.html)):
   - GCC får vara högst 16.2.0 och Binutils högst 2.47.
   - Kör `version-check.sh` från boken.
4. **Partitionera** ([LFS 2.4–2.7](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter02/creatingpartition.html)):

   | Partition | Storlek | Filsystem |
   |---|---|---|
   | EFI System Partition (befintlig) | ≥ 512 MB | FAT32 |
   | LFS-rot | ≥ 150 GB | btrfs |
   | swap | 16 GB | swap |
   | (värddistron, för dualboot och räddning) | | |

   ```bash
   mkfs.btrfs -L lfs /dev/<rot>
   mount /dev/<rot> /mnt && cd /mnt
   btrfs subvolume create @ && btrfs subvolume create @home && btrfs subvolume create @snapshots
   cd / && umount /mnt
   mount -o subvol=@,compress=zstd /dev/<rot> $LFS
   ```

## Fas 1 – LFS 13.1-systemd, kapitel 3–9

Följ boken [kapitel 3–9](https://www.linuxfromscratch.org/lfs/view/stable-systemd/) som den är skriven. Med 16 trådar fungerar `MAKEFLAGS=-j16` bra.

I slutet av kapitel 8, inne i chroot:
```bash
git clone <detta repo> /usr/src/ai-native-lfs        # eller kopiera in det
ln -s /usr/src/ai-native-lfs/lpkg/lpkg.py /usr/bin/lpkg
export LPKG_RECIPES=/usr/src/ai-native-lfs/recipes   # lägg i /etc/profile.d/lpkg.sh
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

Tangentbordet i COSMIC väljs i COSMIC:s inställningar (Inmatningsenheter, Tangentbord). Agenten får ändra `/etc/locale.conf` och `/etc/vconsole.conf` med servern `changes`.

## Fas 2 – Göra systemet bootbart (LFS kapitel 10, med avvikelser)

| LFS | Gör så här i stället / dessutom |
|---|---|
| 10.2 fstab | `UUID=<rot>  /  btrfs  subvol=@,compress=zstd  0 0`, `UUID=<rot> /home btrfs subvol=@home,compress=zstd 0 0`, `UUID=<rot> /.snapshots btrfs subvol=@snapshots,compress=zstd 0 0` (skapa katalogen med `mkdir /.snapshots`) och `UUID=<esp> /boot/efi vfat umask=0077 0 2` |
| 10.3 Linux | **`lpkg install linux-firmware` och `lpkg install linux`** (7.3 med [`recipes/linux/ai-native.config`](../recipes/linux/ai-native.config)), se [kernel.md](kernel.md) |
| 10.4 GRUB | Följ UEFI-delen i [10.4](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter10/grub.html). Kernelsökvägen blir `/@/boot/vmlinuz-ai`, som alltid pekar på den installerade kerneln, och raden `root=UUID=<rot> rootflags=subvol=@ ro`, se [kernel.md](kernel.md#grub-med-btrfs) |

Starta om. Nu bootar systemet med AMD-grafiken. NVIDIA-kortet används inte än.

## Fas 3 – BLFS-bas

Registrera varje paket med `lpkg adopt` efter installationen.

1. **Certifikat:** [libtasn1](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libtasn1.html), [p11-kit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/p11-kit.html), [make-ca](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/make-ca.html)
2. **PAM:** [Linux-PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/linux-pam.html), följt av ombyggnad av [Shadow](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/shadow.html), [libcap med PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/libcap.html) och systemd, enligt anvisningarna på PAM-sidan.
   - **TPM2 först:** bygg [tpm2-tss](https://github.com/tpm2-software/tpm2-tss) innan systemd byggs om. Den finns bara som valfritt beroende på [BLFS systemd-sidan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/systemd.html). Annars saknar systemd TPM2-stöd och `systemd-creds` kan inte binda agentens hemligheter till laptopens TPM, trots att kerneln har drivrutinen (`TCG_CRB` i `hardware.config`).
   - Kontrollera efteråt med `systemd-creds has-tpm2`.
   - **Byt `-D sysusers=false` mot `-D sysusers=true`** i systemds `meson setup`. Boken stänger av `systemd-sysusers` eftersom LFS skapar sina användare för hand, men agenten (`install-agent.sh`), cosmic-greeter och flatpak skapar sina systemanvändare med filer i `/usr/lib/sysusers.d`, som de flesta paket uppströms gör. Utan programmet stannar de med "systemd-sysusers is missing". Befintliga användare och grupper lämnas orörda. Kontrollera med `systemd-sysusers --version`.
3. **Administration:** [Sudo](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/sudo.html), [OpenSSH](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/openssh.html), [Nano](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/nano.html)
4. **Nätverksverktyg:** [cURL](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/curl.html), [Wget](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wget.html), [Git](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/git.html), [libnl](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libnl.html)
5. **Behörigheter:** [GLib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/glib2.html), [Polkit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/polkit.html)
6. **Wifi och nätverk:** [wpa_supplicant](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wpa_supplicant.html), [iw](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/iw.html), [NetworkManager](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/networkmanager.html). `systemctl enable NetworkManager`, och stäng sedan av systemd-networkd (`systemctl disable systemd-networkd`).
7. **Diskar:** [btrfs-progs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/btrfs-progs.html), [dosfstools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/dosfstools.html), [efivar](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efivar.html), [efibootmgr](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efibootmgr.html), [gptfdisk](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gptfdisk.html), [smartmontools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/smartmontools.html), [popt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/popt.html), [json-c](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/json-c.html), [LVM2](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/lvm2.html), [cryptsetup](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/cryptsetup.html). cryptsetup behövs även om du inte krypterar systemdisken: UDisks (fas 6) byggs inte utan den, och den öppnar krypterade USB-minnen och säkerhetskopiediskar
8. **Brandvägg:** `lpkg install nftables` (med libmnl och libnftnl). Det är inte BLFS:s iptables, som byggs utan nftables. Regeluppsättningen släpper inte in något som datorn inte bett om, se [brandvagg.md](brandvagg.md)
9. **Sandlådor:** [libseccomp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libseccomp.html), [Bubblewrap](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bubblewrap.html)
10. **Hårdvara och ström:** [hwdata](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/hwdata.html), [pciutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pciutils.html), [usbutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/usbutils.html), [lm-sensors](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lm-sensors.html), [UPower](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/upower.html), [power-profiles-daemon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/power-profiles-daemon.html), [acpid](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/acpid.html), [BlueZ](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bluez.html). Slå på tjänsterna: `systemctl enable power-profiles-daemon bluetooth`. Energiprofilerna i COSMIC:s panel och agentens `set_power_profile` kräver power-profiles-daemon
11. **Minne:** `lpkg install desktop-defaults`. Det ger zram-swap, systemd-oomd med Fedoras inställningar och `vm.max_map_count` för spel, se [minne.md](minne.md). zstd för zram kräver kerneln från `recipes/linux` med den senaste `ai-native.config`
12. **Valfritt, viloläge till disk** när resten fungerar: `resume=PARTUUID=…` i `grub.cfg`, se [vila.md](vila.md).

## Fas 4 – Grafik: AMD för skärmen, NVIDIA för offload

Detaljerna finns i [nvidia-hybrid.md](nvidia-hybrid.md).

1. **Xorg-bibliotek** (behövs för libglvnd:s libGL/libGLX): följ [introduktionen till Xorg-7](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorg7.html) och bygg sedan [util-macros](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/util-macros.html), [xorgproto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorgproto.html), [libXau](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXau.html), [libXdmcp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXdmcp.html), [xcb-proto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xcb-proto.html), [libxcb](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libxcb.html) och [Xorg Libraries](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7lib.html). Registrera dem som `xorgproto` och `xorg-libs`.
2. **`lpkg install libglvnd`**. Det här **måste** ske före Mesa.
3. **Förutsättningar för Mesa:** [Libdrm](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libdrm.html), [Wayland](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland.html), [Wayland-Protocols](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland-protocols.html), [libxkbcommon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libxkbcommon.html), [LLVM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/llvm.html), [SPIRV-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-headers.html), [SPIRV-Tools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-tools.html), [glslang](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/glslang.html), [Vulkan-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-headers.html) och [Vulkan-Loader](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-loader.html)
   - **[libva](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/libva.html)** också, före Mesa. Då bygger Mesa VA-API-drivrutinen `radeonsi_drv_video.so`, så att AMD-grafiken avkodar video i stället för processorn. Det sparar mycket batteri med video i Firefox. libva och Mesa beror på varandra: bygg libva först, Mesa sedan, och bygg om libva efter Mesa, som BLFS-sidorna säger.
4. **[Mesa](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/mesa.html)** enligt BLFS, men lägg till `-D glvnd=enabled` i `meson setup`. Då installerar Mesa `libEGL_mesa` och `libGLX_mesa` bakom libglvnd, i stället för egna libGL och libEGL. BLFS-redaktörerna supportar inte det här, men GLFS beskriver det i avsnittet "About OpenGL" på [libglvnd-sidan](https://www.linuxfromscratch.org/glfs/view/dev/core/libglvnd.html).
5. **[Xwayland](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xwayland.html)**
6. **`lpkg install nvidia-open nvidia-utils switcheroo-control`**
7. Starta om och **verifiera** enligt [nvidia-hybrid.md](nvidia-hybrid.md#verifiera).

## Fas 5 – AI-agenten

1. **[Rustc](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/rust.html)** (behövs för goose och senare Firefox)
2. **goose:**
   - Kör `lpkg install goose`.
3. **Installera agenten:**
   - Kör `system/install-agent.sh`.
   - Kör `ai-set-key`.
   - Kör `systemctl enable --now ai-goose`.

   Detaljer finns i [agent.md](agent.md).
4. **Valfritt, den lokala modellen** som reserv när nätet ligger nere. Kräver Vulkan från fas 4, [SPIRV-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-headers.html) och [CMake](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/cmake.html):
   - Kör `lpkg install shaderc llama-cpp`.
   - Kör `sudo ai-local fetch` (5,7 GB) och prova med `sudo ai-local on`.

   Se [agent.md](agent.md#lokal-modell).

## Fas 6 – Skrivbord: COSMIC på Wayland

[COSMIC](https://github.com/pop-os/cosmic-epoch) är System76:s skrivbord, skrivet i Rust. Det finns inte i BLFS. Komponenterna byggs med lpkg från recept som genereras ur cosmic-epoch, där varje komponent är låst till en exakt commit (se [cosmic.md](cosmic.md)). BLFS behövs för biblioteken under.

1. **Ljud:** [alsa-lib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-lib.html), [alsa-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-utils.html), [SBC](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/sbc.html), [v4l-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/v4l-utils.html), [PipeWire](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/pipewire.html), [WirePlumber](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/wireplumber.html)
   - **SBC och BlueZ (fas 3) före PipeWire.** Utan SBC bygger PipeWire inget Bluetooth-ljud alls, och trådlösa hörlurar syns inte. Kontrollera i meson-sammanfattningen att `Bluetooth audio` är `YES`.
   - [fdk-aac](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/fdk-aac.html) före PipeWire om du vill ha AAC, som AirPods och många andra hörlurar låter bättre med. Annars blir det SBC.
2. **Typsnitt:** [FreeType](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/freetype2.html), [Fontconfig](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/fontconfig.html), [TTF and OTF fonts](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/TTF-and-OTF-fonts.html), till exempel Noto. COSMIC använder Open Sans och Noto Sans Mono som standard. BLFS-sidan har inga emoji, så kör också **`lpkg install noto-emoji`**, annars blir emoji tomma rutor.
3. **Inmatning och session:** [seatd](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/seatd.html), libevdev, mtdev och libinput från [Xorg Input Drivers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7driver.html), [libdisplay-info](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libdisplay-info.html), [Pixman](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pixman.html), [libei](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libei.html)
4. **Media:** [NASM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/nasm.html), [dav1d](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/dav1d.html), [gstreamer](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gstreamer10.html), [gst-plugins-base](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-base.html), [gst-plugins-good](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-good.html). GStreamer behövs av cosmic-player, dav1d av bland andra cosmic-greeter (AVIF-bakgrunder). För vanlig video också [FFmpeg](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/ffmpeg.html), [gst-libav](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-libav.html) och [gst-plugins-bad](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/gst10-plugins-bad.html): Firefox använder FFmpeg för H.264 och för hårdvaruavkodning med VA-API, och cosmic-player får H.264 och AAC genom gst-libav och VA-API genom gst-plugins-bad. Bygg FFmpeg efter libva (fas 4), så tar den med VA-API av sig själv. BLFS-sidan slår på många valfria bibliotek: ta bort `--enable-…` för dem du hoppar över.
5. **Skrivbordstjänster:** [AccountsService](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/accountsservice.html), [GeoClue](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/geoclue2.html), [gnome-keyring](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gnome-keyring.html), [ModemManager](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/ModemManager.html), [iso-codes](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/iso-codes.html), [desktop-file-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/desktop-file-utils.html), [libnotify](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libnotify.html) (`notify-send`, för agentens notiser), [shared-mime-info](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/shared-mime-info.html)
   - **USB-minnen och nätverksdiskar i filhanteraren.** cosmic-files hittar och monterar diskar genom GIO, och GIO behöver gvfs och UDisks. Utan dem syns inga USB-minnen. Bygg [keyutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/keyutils.html), [libatasmart](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libatasmart.html), [libbytesize](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libbytesize.html), [libnvme](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libnvme.html), [libblockdev](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libblockdev.html), [libgudev](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libgudev.html), [UDisks](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/udisks2.html), [libusb](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libusb.html), [libsecret](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/libsecret.html), [Gcr-4](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gcr4.html) och [gvfs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/gnome/gvfs.html).
     - libblockdev: använd bokens `configure`-rad. Den hoppar över LVM-verktygen men behåller krypto och mdraid, som UDisks kräver.
     - gvfs: lägg till `-D cdda=false` (ingen cd-läsare). Ta bort `-D fuse=false` om FUSE redan är byggt (steg 11), så ser program utan GIO de monterade diskarna under `/run/user/$UID/gvfs`. `-D dnssd=false` kan tas bort efter Avahi (steg 10). SFTP-adresser (`sftp://…`) fungerar med OpenSSH från fas 3.
     - Polkit-reglerna som följer med UDisks låter den inloggade användaren montera USB-minnen utan lösenord. Säkerhetskopiedisken (etikett `ai-backup`) monteras inte av skrivbordet, se [agent.md](agent.md#säkerhetskopior).
6. **Portaler:** [xdg-desktop-portal](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xdg-desktop-portal.html), [libportal](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libportal.html). Portalen för COSMIC (`xdg-desktop-portal-cosmic`) byggs i nästa steg.
7. **COSMIC:** kontrollera först att LLVM från fas 4 byggdes med Clang, som BLFS-sidan gör som standard: cosmic-greeter behöver `libclang.so` för att generera sina PAM-bindningar. Kör sedan `tools/cosmic/install-all.sh` som root. Skriptet tar först en snapshot av `/`. Sedan bygger det `just` och `greetd`, alla komponenter i `cosmic-desktop` och sist Kladd. Det tar några timmar: ungefär 25 Rust-byggen som hämtar sina crates från crates.io. Kör om skriptet efter ett fel, så hoppas färdiga paket över.
8. **Inloggning:** `systemctl enable cosmic-greeter`. Det ger greetd med COSMIC:s inloggningsskärm som `display-manager.service`. Starta om.
9. **Program:**
   - **Kladd**, din egen texteditor för text, Markdown, Word, OpenDocument, PDF, PowerPoint och kod. Den installeras av `install-all.sh`, eller separat med `lpkg install kladd`. Receptet är låst till taggen v2.21.1, och för att uppgradera ändrar du version och commit i `recipes/kladd/recipe.toml`. Kladd blir **standardprogram** för text, Markdown, kod, Word, OpenDocument, PDF och CSV, men inte för webbsidor. Det styrs av `/etc/xdg/mimeapps.list`, som går före COSMIC:s egna förval. Ditt eget val i COSMIC:s inställningar går i sin tur före den filen. Kladd behöver alsa-lib (steg 1) för att bygga. Den använder också flera program när de finns:
     - `git` för Git-panelen
     - CUPS (`lp`) för utskrift
     - LibreOffice för ovanliga format
     - Hunspell-ordlistor i `/usr/share/hunspell` för stavningskontroll
   - [Firefox](https://www.linuxfromscratch.org/blfs/view/stable-systemd/xsoft/firefox.html). Firefox kräver Rust, LLVM/Clang, Node.js och cbindgen och är ett av de längsta byggena. Mozillas egen Flatpak (`flatpak install flathub org.mozilla.firefox`, efter steg 11) är ett alternativ som uppdateras utan ombygge.
   - COSMIC har egen terminal, filhanterare, texteditor, bildvisare och mediaspelare.

10. **Utskrift:**
    - [GnuTLS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gnutls.html) (med Nettle) och [Avahi](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/avahi.html). Avahi behövs för att hitta skrivare på nätet. libusb, som CUPS behöver för USB-skrivare, byggdes i steg 5.
    - [CUPS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups.html), med användaren `lp` och gruppen `lpadmin` som sidan beskriver. Lägg dig själv i `lpadmin`.
    - Filtren: [Little CMS](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lcms2.html), [Qpdf](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/qpdf.html), [Poppler](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/poppler.html), [pdfio](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pdfio.html), [MuPDF](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/mupdf.html), [ghostscript](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/gs.html) (efter CUPS, för dess `cups`-enhet), [libcupsfilters](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/libcupsfilters.html), [libppd](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/libppd.html), [cups-filters](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups-filters.html) och [cups-browsed](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/cups-browsed.html). libcupsfilters bygger inte utan DejaVu-typsnitten.
    - `systemctl enable cups avahi-daemon`. Skrivare på nätet hittas med mDNS, så brandväggen måste släppa in svaren: `install -m 644 /usr/share/doc/nftables/ai-examples/mdns.nft /etc/nftables.d/` och `systemctl reload nftables` (se [brandvagg.md](brandvagg.md)).
    - De flesta skrivare från de senaste tio åren klarar IPP Everywhere och behöver ingen drivrutin: `lpadmin -p NAMN -E -v ipp://ADRESS/ipp/print -m everywhere`, eller lägg till dem i COSMIC:s inställningar. Äldre skrivare kan behöva [Gutenprint](https://www.linuxfromscratch.org/blfs/view/stable-systemd/pst/gutenprint.html).
    - Agenten ser skrivarna och kön via `printers` och säger till när en skrivare har stannat (se [agent.md](agent.md#hälsokollen)).

11. **Flatpak och Flathub** för program som inte byggs här, som Steam, Discord och Spotify. Bygg först FUSE, GnuPG med GPGME, libarchive, JSON-GLib, AppStream, gdk-pixbuf och xdg-dbus-proxy från BLFS. Kör sedan `lpkg install pyparsing libostree flatpak`. Flathub är tillagt från början, och `/var/lib/flatpak` blir en egen subvolym utanför snapshots. Kör sist `tools/cosmic/install-all.sh` igen: då byggs också COSMIC Store. Se [flatpak.md](flatpak.md).

## Fas 7 – AI i skrivbordet

Klart:

- `ai` i terminalen och `ai <fråga>` i COSMIC:s launcher. Båda installeras av `install-agent.sh`. Lägg till din användare med `usermod -aG ai-users <användare>`, se [agent.md](agent.md#fråga-agenten-ai-och-launchern).
- MCP-servern `packages`: agenten kan se installerade paket, ändrade filer, paket som behöver byggas om och nya recept, se [agent.md](agent.md#mcp-servern-packages).
- MCP-servern `network`: NetworkManagers status, enheter, anslutningar och wifi, utan lösenord, se [agent.md](agent.md#mcp-servern-network).
- MCP-servern `hardware`: drivrutiner, grafikkortens strömläge, temperaturer, batteri, radio och strömprofil, se [agent.md](agent.md#mcp-servern-hardware).
- MCP-servern `snapshot` och kommandot `ai-snapshot`: btrfs-snapshots av `/`. Agenten får skapa snapshots via en root-hjälpare som frågar polkit. Ta bort och rulla tillbaka kan bara du, se [agent.md](agent.md#snapshots).
- MCP-servern `actions`: agenten kan starta om tjänster och ansluta eller koppla från sparade nätverk. polkit-regeln säger ja till just det och nej till allt annat, se [agent.md](agent.md#mcp-servern-actions).
- Godkännanden: `ai` frågar både i terminalen och i en notis med knappar. Ett svar med `a` eller *Always allow* ger ett stående godkännande, och listan sköter du med `ai-approvals`, se [agent.md](agent.md#stående-godkännanden).
- lpkg tar en snapshot före varje `install` och `remove`, se [lpkg.md](lpkg.md#snapshot-före-ändringar).
- Säkerhetskopior: en snapshot av `/home` varje timme, och kopior av `/` och `/home` till en krypterad USB-disk med etiketten `ai-backup` när den kopplas in, se [agent.md](agent.md#säkerhetskopior). Förbered disken direkt: det är det enda som skyddar dina filer om laptopens disk går sönder.
- Appleten i COSMIC-panelen (`cosmic-applet-ai`): samtal med agenten, läget som ikon och knappar för godkännanden. Den installeras av `install-all.sh` och finns i standardpanelen, se [agent.md](agent.md#appleten-i-cosmic-panelen).
- MCP-servern `changes`: agenten kan ändra konfigurationsfiler i `/etc` och installera paket med lpkg. Polkit-regeln `50-ai-changes.rules` säger vilka filer och paket. Root-hjälparen `ai-changesd` tar en snapshot först och sparar varje ändring, så att den kan ångras med `ai-changes undo`. Se [agent.md](agent.md#mcp-servern-changes).
- Hälsokollen `ai-health`: varje timme letar en timer efter trasiga units, full disk, en kernel som kräver omstart, paket som behöver byggas om, snapshots som inte fungerar och krascher. Nya problem ger en notis med knappen *Ask the agent*, och appleten visar dem. Se [agent.md](agent.md#hälsokollen).
- Säkerhetsmeddelanden `ai-advisories`: varje dag hämtas LFS- och BLFS-redaktörernas säkerhetsmeddelanden och jämförs med versionerna i lpkg-databasen, även de LFS-paket som registrerats med `lpkg adopt`. Paket som berörs blir fynd i hälsokollen, och agenten läser meddelandena med `security_advisories`. Se [agent.md](agent.md#säkerhetsmeddelanden).
- Säkerhetsuppdateringar av LFS-paket: recept enligt LFS utvecklingsbok för de paket som säkerhetsmeddelandena träffade i ett nybyggt 13.1 (`openssl`, `expat`, `pcre2`, `util-linux`, `vim`, `zlib`, `d-bus`, `libffi`, `patch`, `pkgconf`, och `shadow` enligt BLFS). `lpkg install` ersätter den handbyggda versionen, och lpkg byter ut filer atomärt så att program som använder biblioteken inte kraschar. Se [lpkg.md](lpkg.md#säkerhetsuppdateringar-av-lfs-paket).
- Den lokala modellen: llama.cpp med Vulkan på RTX 5060 (`recipes/shaderc`, `recipes/llama-cpp`), Qwen3.5-9B låst med sha256, `ai-llm.service` i en egen sandlåda och `sudo ai-local on|off` för att byta. Se [agent.md](agent.md#lokal-modell).
