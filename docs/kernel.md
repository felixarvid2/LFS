# Kernel

## Val av version: 6.18 LTS

LFS 13.1 använder Linux 7.1.8. Här används i stället **6.18.x LTS** ([`recipes/linux`](../recipes/linux/recipe.toml)), av tre skäl:

- NVIDIA-modulerna byggs utanför kernelträdet och halkar efter nya kernelversioner. GLFS rekommenderar Linux 6.17.x–7.3.x för NVIDIA 620.73.04, och 6.18 ligger inom det spannet.
- 7.1-serien är redan EOL.
- LTS-serien får säkerhetsrättningar i flera år.

Uppdatera kernel så här:
1. Ändra `version` och `sha256` i receptet. Kontrollsummorna finns i `https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc`.
2. Kör `lpkg install linux`.
3. Kör `lpkg needs-rebuild`. Den visar att `nvidia-open` behöver byggas om.
4. Kör `lpkg install nvidia-open`.
5. Uppdatera `grub.cfg`.

## Konfiguration

Receptet bygger konfigurationen i fem steg:

1. **Bas:** `make defconfig`. Om `KCONFIG_BASE=/sökväg/till/config` är satt används den filen i stället, till exempel distrons `/proc/config.gz` uppackad.
2. **Om `recipes/linux/lsmod.txt` finns:** `make localmodconfig` stänger av alla moduler som live-systemet inte laddade. Den kan bara ta bort, aldrig lägga till. Med `defconfig` som bas saknas därför drivrutiner som inte finns i `defconfig`, och det gäller wifi och ljud på den här laptopen (se steg 4).
3. **Fragmentet [`ai-native.config`](../recipes/linux/ai-native.config)** slås ihop med `merge_config.sh`. Det innehåller:
   - LFS och systemd: cgroups, devtmpfs, inotify, fanotify, seccomp, BPF och PSI
   - sandlådor: namespaces och Landlock
   - UEFI: EFI-stub och efivarfs
   - NVMe, btrfs, vfat för ESP, dm-crypt och zram
   - Ryzen: amd-pstate, amd_pmc för suspend, pinctrl-amd och i2c-designware för touchpaden, samt k10temp
   - amdgpu med DC, fbdev-emulering och backlight
   - **nouveau som modul** (svartlistad). Precis som i GLFS byggs den bara för att NVIDIA-modulerna ska hitta de DRM-hjälpfunktioner de behöver.
   - wifi- och Bluetooth-ramverk, UVC-webbkamera, HDA-ljud, USB-C/UCSI och nftables
4. **Fragmentet [`hardware.config`](../recipes/linux/hardware.config)** (om det finns) slås ihop efter `ai-native.config`. Det är framtaget ur `lsmod.txt` och slår på det `defconfig` saknar: Realtek RTL8852BE-wifi (rtw89), MediaTek-Bluetooth, AMD ACP/SOF-ljud med SoundWire, KVM, PSP/TEE och `amd_pmf`, `ideapad_laptop`, NPU:n (`amdxdna`), AES-NI och `ntsync` för Wine/Proton.
5. **`make olddefconfig`**

Båda fragmenten är validerade mot 6.18.67 genom receptets egna steg: alla 101 + 58 symboler hamnar som det står. Utan `hardware.config` byggdes 91 av modulerna i `lsmod.txt` inte.

Lägg till en sak senare:
- Lägg till raden i `ai-native.config` och bygg om med `lpkg install linux`.
- Kontrollera att den fick rätt värde: `grep CONFIG_X /boot/config-$(uname -r)`.

### Ljud och wifi

Laptopen har Realtek RTL8852BE (wifi), MediaTek-Bluetooth och AMD ACP/SOF-ljud, enligt `lsmod.txt`. Drivrutinerna finns i `hardware.config`. Byter du dator: ta en ny `lsmod.txt` och skriv ett nytt `hardware.config`. Alternativet är att använda distrons konfiguration som bas (`KCONFIG_BASE`), för då har `localmodconfig` allt att välja bland.

Lenovos WMI-moduler (`lenovo_wmi_gamezone` m.fl.) och `yogafan` finns inte i 6.18, de kom senare. Prestandaprofilerna sköts i stället av `ideapad_laptop` och `amd_pmf` (`powerprofilesctl`).

## Firmware

- **AMD-grafiken, wifi och Bluetooth:** `lpkg install linux-firmware`. Det installerar allt, 1–2 GB. Se receptet om du vill banta.
- **NVIDIA GSP-firmware:** följer med `nvidia-utils` och installeras i `/usr/lib/firmware/nvidia/<version>/`.
- **CPU-mikrokod (AMD):** finns i linux-firmware under `amd-ucode/`. Tidig laddning kräver en initramfs, se [BLFS About initramfs](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/initramfs.html). Annars laddas mikrokoden sent, vilket fungerar men är mindre bra.

## GRUB med btrfs

Roten ligger i subvolymen `@`. GRUB ser btrfs-volymens toppnivå, så sökvägarna får prefixet `/@`:

```
menuentry "AI-native LFS (6.18.67-ai)" {
    insmod part_gpt
    insmod btrfs
    search --no-floppy --fs-uuid --set=root <rot-UUID>
    linux  /@/boot/vmlinuz-6.18.67-ai root=UUID=<rot-UUID> rootflags=subvol=@ ro
}
```

- Ingen initramfs behövs: btrfs och NVMe är inbyggda i kerneln.
- Kryptering med LUKS kräver däremot en initramfs.
- `nvidia_drm.modeset=1` behövs inte på kernelraden, eftersom det sätts i `/usr/lib/modprobe.d/nvidia.conf`.
