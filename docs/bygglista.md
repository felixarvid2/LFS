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

## Fas 2 – Göra systemet bootbart (LFS kapitel 10, med avvikelser)

| LFS | Gör så här i stället / dessutom |
|---|---|
| 10.2 fstab | `UUID=<rot>  /  btrfs  subvol=@,compress=zstd  0 0`, `UUID=<rot> /home btrfs subvol=@home,compress=zstd 0 0` och `UUID=<esp> /boot/efi vfat umask=0077 0 2` |
| 10.3 Linux | **`lpkg install linux-firmware` och `lpkg install linux`** (7.3 med [`recipes/linux/ai-native.config`](../recipes/linux/ai-native.config)), se [kernel.md](kernel.md) |
| 10.4 GRUB | Följ UEFI-delen i [10.4](https://www.linuxfromscratch.org/lfs/view/stable-systemd/chapter10/grub.html). Kernelsökvägen blir `/@/boot/vmlinuz-7.3.8-ai` och raden `root=UUID=<rot> rootflags=subvol=@ ro`, se [kernel.md](kernel.md#grub-med-btrfs) |

Starta om. Nu bootar systemet med AMD-grafiken. NVIDIA-kortet används inte än.

## Fas 3 – BLFS-bas

Registrera varje paket med `lpkg adopt` efter installationen.

1. **Certifikat:** [libtasn1](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libtasn1.html), [p11-kit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/p11-kit.html), [make-ca](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/make-ca.html)
2. **PAM:** [Linux-PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/linux-pam.html), följt av ombyggnad av [Shadow](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/shadow.html), [libcap med PAM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/libcap.html) och systemd, enligt anvisningarna på PAM-sidan.
   - **TPM2 först:** bygg [tpm2-tss](https://github.com/tpm2-software/tpm2-tss) innan systemd byggs om. Den finns bara som valfritt beroende på [BLFS systemd-sidan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/systemd.html). Annars saknar systemd TPM2-stöd och `systemd-creds` kan inte binda agentens hemligheter till laptopens TPM, trots att kerneln har drivrutinen (`TCG_CRB` i `hardware.config`).
   - Kontrollera efteråt med `systemd-creds has-tpm2`.
3. **Administration:** [Sudo](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/sudo.html), [OpenSSH](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/openssh.html), [Nano](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/nano.html)
4. **Nätverksverktyg:** [cURL](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/curl.html), [Wget](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wget.html), [Git](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/git.html), [libnl](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/libnl.html)
5. **Behörigheter:** [GLib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/glib2.html), [Polkit](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/polkit.html)
6. **Wifi och nätverk:** [wpa_supplicant](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/wpa_supplicant.html), [iw](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/iw.html), [NetworkManager](https://www.linuxfromscratch.org/blfs/view/stable-systemd/basicnet/networkmanager.html). Stäng sedan av systemd-networkd.
7. **Diskar:** [btrfs-progs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/btrfs-progs.html), [dosfstools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/dosfstools.html), [efivar](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efivar.html), [efibootmgr](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/efibootmgr.html), [gptfdisk](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gptfdisk.html), [smartmontools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/smartmontools.html). [cryptsetup](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/cryptsetup.html) om du vill kryptera
8. **Brandvägg:** [iptables](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/iptables.html) och [kapitlet om brandvägg](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/firewall.html)
9. **Sandlådor:** [libseccomp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libseccomp.html), [Bubblewrap](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bubblewrap.html)
10. **Hårdvara och ström:** [hwdata](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/hwdata.html), [pciutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/pciutils.html), [usbutils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/usbutils.html), [lm-sensors](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/lm-sensors.html), [UPower](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/upower.html), [power-profiles-daemon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/power-profiles-daemon.html), [acpid](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/acpid.html), [BlueZ](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/bluez.html)

## Fas 4 – Grafik: AMD för skärmen, NVIDIA för offload

Detaljerna finns i [nvidia-hybrid.md](nvidia-hybrid.md).

1. **Xorg-bibliotek** (behövs för libglvnd:s libGL/libGLX): följ [introduktionen till Xorg-7](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorg7.html) och bygg sedan [util-macros](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/util-macros.html), [xorgproto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xorgproto.html), [libXau](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXau.html), [libXdmcp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libXdmcp.html), [xcb-proto](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xcb-proto.html), [libxcb](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libxcb.html) och [Xorg Libraries](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/x7lib.html). Registrera dem som `xorgproto` och `xorg-libs`.
2. **`lpkg install libglvnd`**. Det här **måste** ske före Mesa.
3. **Förutsättningar för Mesa:** [Libdrm](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/libdrm.html), [Wayland](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland.html), [Wayland-Protocols](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/wayland-protocols.html), [libxkbcommon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libxkbcommon.html), [LLVM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/llvm.html), [SPIRV-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-headers.html), [SPIRV-Tools](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/spirv-tools.html), [glslang](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/glslang.html), [Vulkan-Headers](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-headers.html) och [Vulkan-Loader](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/vulkan-loader.html)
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

## Fas 6 – Skrivbord: KDE Plasma på Wayland

1. **Ljud:** [alsa-lib](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-lib.html), [alsa-utils](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/alsa-utils.html), [PipeWire](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/pipewire.html), [WirePlumber](https://www.linuxfromscratch.org/blfs/view/stable-systemd/multimedia/wireplumber.html)
2. **Typsnitt:** [FreeType](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/freetype2.html), [Fontconfig](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/fontconfig.html), [TTF and OTF fonts](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/TTF-and-OTF-fonts.html), till exempel Noto
3. **[Qt 6](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/qt6.html).** Bygg med `-j6`–`-j8` med 16 GB RAM. Hoppa över QtWebEngine tills ett program kräver det.
4. **KDE:**
   1. [KDE Preliminaries](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/kdeintro.html)
   2. [Extra-CMake-Modules](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/extra-cmake-modules.html)
   3. [Phonon](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/phonon.html)
   4. [Polkit-Qt](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/polkit-qt.html)
   5. [plasma-wayland-protocols](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/plasma-wayland-protocols.html)
   6. [KF6, förberedelser](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/kf6-intro.html)
   7. [Bygga KF6](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/frameworks6.html)
   8. [Bygga Plasma](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/plasma-all.html)
5. **Inloggning och portaler:** [SDDM](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/sddm.html), [xdg-desktop-portal](https://www.linuxfromscratch.org/blfs/view/stable-systemd/x/xdg-desktop-portal.html)
6. **Program:** [Konsole](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/konsole.html), [Dolphin](https://www.linuxfromscratch.org/blfs/view/stable-systemd/kde/dolphin.html), [Firefox](https://www.linuxfromscratch.org/blfs/view/stable-systemd/xsoft/firefox.html). Firefox kräver Rust, LLVM/Clang, Node.js och cbindgen och är ett av de längsta byggena.

## Fas 7 – AI i skrivbordet (kommande)

- KRunner-plugin: `ai: …`
- Plasma-widget med chatt och status, som pratar med `goose serve` via ACP
- Notiser med knapparna Godkänn och Neka
- Fler MCP-servrar: `network` (NetworkManager), `packages` (`lpkg --json`), `hardware`, `snapshot` (btrfs), samt skrivande verktyg bakom polkit
