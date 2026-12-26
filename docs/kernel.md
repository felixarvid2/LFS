# Kernel

## Val av version: 7.3 (stabil)

LFS 13.1 använder Linux 7.1.8. Här används i stället **7.3.x** ([`recipes/linux`](../recipes/linux/recipe.toml)):

- 7.1-serien är redan EOL.
- NVIDIA-modulerna byggs utanför kernelträdet och halkar efter nya kernelversioner. GLFS rekommenderar Linux 6.17.x–7.3.x för NVIDIA 620-serien, och 7.3 är den nyaste i det spannet.
- 7.3 har Lenovos WMI-drivrutiner (`lenovo-wmi-gamezone`, `lenovo-wmi-other`, `yogafan`) som laptopen använder för prestandalägen och fläktstyrning. De finns inte i 6.18 LTS.
- Nyare kernel ger bättre stöd för amdgpu, NPU:n (`amdxdna`) och wifi (rtw89).

7.3 är **inte** LTS och får rättningar ungefär till februari–mars 2027. Planen är att byta till nästa LTS-kernel (troligen 7.4) när NVIDIA stödjer den. Vill du hellre ha en kernel med flera års stöd fungerar 6.18 LTS också. Fragmenten är validerade mot den med, men Lenovo-raderna i `hardware.config` blir då verkningslösa.

Uppdatera kernel så här:
1. Ändra `version` och `sha256` i receptet. Kontrollsummorna finns i `https://cdn.kernel.org/pub/linux/kernel/v7.x/sha256sums.asc`. Byter du huvudversion (till exempel 7.3 → 7.4): ändra även `v7.x` i `url` vid behov, och validera fragmenten igen (se nedan).
2. Kör `lpkg install linux`.
3. Kör `lpkg needs-rebuild`. Den visar att `nvidia-open` behöver byggas om.
4. Kör `lpkg install nvidia-open`.

`grub.cfg` behöver inte ändras: den startar `/boot/vmlinuz-ai`, som receptet pekar om till den nya kerneln.

## Konfiguration

Receptet bygger konfigurationen i fem steg:

1. **Bas:** `make defconfig`. Om `KCONFIG_BASE=/sökväg/till/config` är satt används den filen i stället, till exempel distrons `/proc/config.gz` uppackad.
2. **Om `recipes/linux/lsmod.txt` finns:** `make localmodconfig` stänger av alla moduler som live-systemet inte laddade. Den kan bara ta bort, aldrig lägga till. Med `defconfig` som bas saknas därför drivrutiner som inte finns i `defconfig`, och det gäller wifi och ljud på den här laptopen (se steg 4).
3. **Fragmentet [`ai-native.config`](../recipes/linux/ai-native.config)** slås ihop med `merge_config.sh`. Det innehåller:
   - LFS och systemd: cgroups, devtmpfs, inotify, fanotify, seccomp, BPF och PSI
   - sandlådor: namespaces och Landlock
   - UEFI: EFI-stub och efivarfs
   - start från USB-minne utan initramfs: xHCI, USB-lagring (även UAS) och SCSI-diskdrivrutinen är inbyggda, så att kerneln hittar `root=PARTUUID=` på live-USB:n själv (se [installation.md](installation.md))
   - NVMe, btrfs, vfat för ESP, dm-crypt med XTS och zram (med zstd och lz4). Utan XTS öppnas ingen LUKS-volym, eftersom aes-xts-plain64 är cryptsetups standard. `defconfig` saknar den, och `lsmod.txt` kan inte visa den eftersom Pop!_OS har den inbyggd
   - Ryzen: amd-pstate med schedutil som reserv om den faller tillbaka till acpi-cpufreq (`defconfig` lämnar `userspace` som standard, som låser frekvensen), powersave för power-profiles-daemon, amd_pmc för suspend, pinctrl-amd och i2c-designware för touchpaden, samt k10temp
   - amdgpu med DC, fbdev-emulering och backlight
   - **nouveau som modul** (svartlistad). Precis som i GLFS byggs den bara för att NVIDIA-modulerna ska hitta de DRM-hjälpfunktioner de behöver.
   - wifi- och Bluetooth-ramverk, UVC-webbkamera, HDA-ljud, USB-C/UCSI och nftables
   - vardagsbruk som `defconfig` saknar:
     - Bluetooth-möss och Bluetooth-tangentbord (`UHID`, `BT_HIDP`)
     - internet via USB från mobilen (RNDIS, CDC NCM, iPhone)
     - VPN (`TUN`, WireGuard, och policy-routing för IPv6 så att all trafik kan gå genom en WireGuard-tunnel), bryggat nät och vhost för KVM, veth och overlayfs för containrar
     - NAT, `fib` och `ct mark` i nftables, för podman med root (`NFT_NAT`, `NFT_MASQ`, `NFT_FIB_*`, `NF_CONNTRACK_MARK`), och `CFS_BANDWIDTH` för `CPUQuota=` och `podman run --cpus`
     - virtuella nät i [Nätlabb](natlabb.md): VLAN, VXLAN, bonding, Open vSwitch, `netem` och `tbf`, `nft`-tabeller för bryggor och portar, `log`, `redirect` och `queue`, IPsec över IPv4 (`INET_ESP`), QoS (`HTB`, `flower`, `pedit`), VRF, MPLS, PPPoE och simulerade radiokort (`MAC80211_HWSIM`)
     - spelkontroller (Xbox, DualSense, Switch, Steam) och Logitechs mottagare
     - NTFS, SquashFS och USB-seriell
4. **Fragmentet [`hardware.config`](../recipes/linux/hardware.config)** (om det finns) slås ihop efter `ai-native.config`. Det är framtaget ur `lsmod.txt` och slår på det `defconfig` saknar: Realtek RTL8852BE-wifi (rtw89), MediaTek-Bluetooth, AMD ACP/SOF-ljud med SoundWire, KVM, PSP/TEE och `amd_pmf`, `ideapad_laptop`, NPU:n (`amdxdna`), AES-NI och `ntsync` för Wine/Proton.
5. **`make olddefconfig`**

Båda fragmenten är validerade mot 7.3.11 genom receptets egna steg: alla 196 + 66 symboler hamnar som det står (kontrollerat 2026-12-25). De fem raderna för MPLS kom till efteråt och är kontrollerade med samma steg mot 7.3.10 (201 + 66). Utan `hardware.config` byggdes 91 av modulerna i `lsmod.txt` inte.

Provbyggt 2026-12-25: 7.3.11 med den här konfigurationen (i en container, inte på laptopen):
- `lpkg build linux` på 4 vCPU: 35 min, medan andra byggen gick samtidigt. 294 moduler (65 MB), `bzImage` 16 MB, med mikrokoden för laptopens processor (`microcode_amd_fam19h.bin`) inbyggd.
- `nvidia-open` 620.85.02 mot samma träd: 2 min 16 s, inga fel, vermagic `7.3.11-ai`.
- Startad i qemu: laptopens drivrutiner (amdgpu, rtw89, btusb, ljudet, Lenovos WMI, `amdxdna`) laddas, brandväggens regler godkänns, och `nvidia.ko` laddas och stannar först vid att det inte finns något NVIDIA-kort i den virtuella maskinen. Nätlabbs nättester kör på den, se [natlabb.md](natlabb.md#provat).

Provbyggt 2026-12-22: 7.3.10 med den dåvarande konfigurationen (i en container, inte på laptopen):
- `lpkg build linux` på 4 vCPU: 35 min, varav 20 min kompilering och resten paketering. Inga fel eller varningar, 266 moduler (63 MB), `bzImage` 16 MB. Ingen mikrokod byggdes in, eftersom byggmaskinen har en Intel-processor.
- `nvidia-open` 620.73.04 mot samma träd: 94 s, inga fel, vermagic `7.3.10-ai`, inga olösta symboler.
- Startad i qemu: brandväggens regler och regler som netavarks (NAT, `fib`, `ct mark`) laddas, och `cpu.max` och `pids.max` finns. Utan NAT-modulerna avvisas netavark-reglerna.

Provbyggt 2026-12-09 med 7.3.8 och den dåvarande konfigurationen (på en annan maskin, inte målet):
- `make -j4` på 4 vCPU (Xeon 2,1 GHz): 14 min, utan varningar. Det blev 200 moduler (58 MB), och `bzImage` blev 16 MB. På laptopens Ryzen 7 med `-j16` blir det troligen 4–6 min.
- `nvidia-open` 620.73.04 mot samma träd: 61 s, inga fel, vermagic `7.3.8-ai`. NVIDIA-bygget ger tusentals objtool-varningar (`'naked' return found in MITIGATION_RETHUNK build`). De kommer från NVIDIA:s förkompilerade `nv-kernel.o_binary` och är väntade.
- Objtool behöver libelf-headers (`gelf.h`). På LFS kommer de från elfutils i kapitel 8, som receptet redan kräver.

Lägg till en sak senare:
- Lägg till raden i `ai-native.config` och bygg om med `lpkg install linux`.
- Kontrollera att den fick rätt värde: `grep CONFIG_X /boot/config-$(uname -r)`.

### Ljud och wifi

Laptopen har Realtek RTL8852BE (wifi), MediaTek-Bluetooth och AMD ACP/SOF-ljud, enligt `lsmod.txt`. Drivrutinerna finns i `hardware.config`. Byter du dator: ta en ny `lsmod.txt` och skriv ett nytt `hardware.config`. Alternativet är att använda distrons konfiguration som bas (`KCONFIG_BASE`), för då har `localmodconfig` allt att välja bland.

Lenovos WMI-moduler (`lenovo-wmi-gamezone`, `lenovo-wmi-other`, `lenovo-wmi-hotkey-utilities`) och fläktsensorn `yogafan` finns i `hardware.config`. De kräver 7.x och finns inte i 6.18.

### Wifi: landets regler

Vilka kanaler och vilken effekt wifi får använda skiljer sig mellan länder. Kerneln läser reglerna ur `regulatory.db`, som receptet `wireless-regdb` installerar i `/usr/lib/firmware`. Filen är signerad, och kerneln har nyckeln. Utan den gäller bara kernelns inbyggda världsregler:

| | Utan `wireless-regdb` | Med, i Sverige |
|---|---|---|
| 5 GHz, kanal 36 | 20 dBm, bara lyssna | 23 dBm |
| 5 GHz, kanal 100 | 20 dBm, bara lyssna | 26 dBm (med radarkontroll) |
| 6 GHz (inte laptopens kort) | Avstängt | 23 dBm |

"Bara lyssna" betyder att datorn kan ansluta till ett nät som redan sänder på kanalen, men inte leta aktivt eller dela ut ett eget nät där.

Landet tas från tidszonen varje gång wifi-kortet dyker upp (`/usr/libexec/setregdomain`, samma sätt som Fedora). Kontrollera med `iw reg get`. Vill du välja själv:

```bash
echo 'options cfg80211 ieee80211_regdom=NO' | sudo tee /etc/modprobe.d/regdomain.conf   # gäller från nästa omstart
```

## Firmware

- **AMD-grafiken, wifi och Bluetooth:** `lpkg install linux-firmware`. Det installerar allt, 1–2 GB. Se receptet om du vill banta.
- **NVIDIA GSP-firmware:** följer med `nvidia-utils` och installeras i `/usr/lib/firmware/nvidia/<version>/`.
- **CPU-mikrokod (AMD):** finns i linux-firmware under `amd-ucode/`. Kerneln letar bara efter mikrokod i en initramfs och i firmware som är inbyggd i kernelfilen. Sen laddning är avslagen. Utan initramfs skulle filen i `/usr/lib/firmware` alltså aldrig användas, och processorn skulle köra den mikrokod som BIOS har med sig.
  - Därför bygger kernelreceptet in AMD:s filer med `CONFIG_EXTRA_FIRMWARE`, för alla processorfamiljer (300 kB). Zen 4 använder `amd-ucode/microcode_amd_fam19h.bin`. ISO-filen v0.1.0 saknar dem, eftersom receptet då valde efter byggdatorn, som hade en Intel-processor. Det kräver att `linux-firmware` är installerat före `linux`.
  - **Ny mikrokod i linux-firmware kommer inte med förrän du bygger om kerneln** (`lpkg install linux`).
  - På Zen 3, 4 och 5 jämför kerneln varje mikrokodspatch med en lista över kända SHA256-summor (`amd_shas.c`). En patch som är nyare än kernelns lista avvisas med `No sha256 digest for patch ID …`. Då hjälper en nyare kernel, inte en nyare linux-firmware.
  - Bygget avbryts om `CONFIG_EXTRA_FIRMWARE` försvinner i `make olddefconfig`, vilket händer med en `KCONFIG_BASE` där `CONFIG_FW_LOADER` är en modul.
  - Vill du ha andra filer: sätt `MICROCODE_FW` till dem, med mellanslag mellan, eller till tomt för att låta bli.
  - Kontroll efter start: `journalctl -k -b | grep -i microcode`. Raden `Updated early from: 0x… to 0x…` betyder att filen hade nyare mikrokod än BIOS. Står det bara `Current revision` var BIOS:ens lika ny, vilket är vanligt för bärbara Ryzen där AMD levererar rättningar via BIOS-uppdateringar.

## GRUB med btrfs

Roten ligger i subvolymen `@`. GRUB ser btrfs-volymens toppnivå, så sökvägarna får prefixet `/@`. `ai-install` skriver `/boot/grub/grub.cfg`, både på USB-minnet och vid installationen ([installation.md](installation.md)):

```
search --no-floppy --fs-uuid --set=root <rot-UUID>

menuentry "AI-native LFS" {
    linux /@/boot/vmlinuz-ai root=PARTUUID=<rot-PARTUUID> rootwait rootflags=subvol=@ ro resume=PARTUUID=<swap-PARTUUID>
}
if [ -f /@/boot/vmlinuz-good ]; then
menuentry "AI-native LFS: last working kernel, text console" {
    linux /@/boot/vmlinuz-good <samma rad> systemd.unit=multi-user.target
}
fi
```

På USB-minnet heter posten "AI-native LFS (live)" och har ingen `resume=`, eftersom minnet inte har swap.

- **Två olika id:n.** `search --fs-uuid` letar efter filsystemet och tar btrfs-volymens UUID (`blkid -s UUID -o value /dev/<rot>`). `root=` läses av kerneln själv, och utan initramfs förstår den bara partitionens id, `PARTUUID=` (`blkid -s PARTUUID -o value /dev/<rot>`), eller `PARTLABEL=`, inte `UUID=` (`block/early-lookup.c`). Med `root=UUID=` stannar starten med "VFS: Cannot open root device".
- `rootwait` låter kerneln vänta tills NVMe-disken eller USB-minnet har dykt upp, i stället för att ge upp om den inte hunnit. USB-minnet tar någon sekund längre.

- `/boot/vmlinuz-ai` är en symlänk som kernelreceptet lägger till och som alltid pekar på den installerade kerneln. Därför behöver `grub.cfg` inte ändras när `lpkg upgrade` byter kernel. Den gamla kernelfilen tas bort vid uppgraderingen, så en rad med versionsnumret skulle sluta fungera.
- `/boot/vmlinuz-good` är [räddningskerneln](#räddningskerneln). Posten syns först när den finns.
- Ingen initramfs behövs: btrfs, NVMe och USB-lagring är inbyggda i kerneln.
- LFS-roten krypteras inte (beslut 2026-12-11), så någon initramfs behövs inte för det heller. Kryptering skulle kräva en initramfs, lösenord vid varje start, krypterad swap för viloläget och ett extra steg vid rollback från USB-minne. Upplåsning med enbart TPM skyddar dåligt med Secure Boot avstängt. Backupdisken krypteras fortfarande med LUKS, se [agent.md](agent.md#säkerhetskopior). Ändras beslutet senare måste disken krypteras i efterhand med `cryptsetup reencrypt`, och först efter en färsk säkerhetskopia.
- `nvidia_drm.modeset=1` behövs inte på kernelraden, eftersom det sätts i `/usr/lib/modprobe.d/nvidia.conf`.

### Räddningskerneln

`lpkg` tar bort den gamla kerneln när den nya installeras. Startar inte den nya går det alltså inte att välja den gamla, och utan mer än så skulle du behöva USB-minnet. Därför sparar `desktop-defaults` en kopia av den senaste kerneln som fungerade, `/boot/vmlinuz-good`:

- `kernel-good.timer` tittar tre minuter efter starten om någon är inloggad på skrivbordet. Då har disken, grafiken och inloggningen fungerat, och kerneln kopieras. Är ingen inloggad försöker den igen var tionde minut.
- En kernel som installerats efter starten sparas inte, eftersom den inte är provad.

**Startar datorn inte efter en kerneluppdatering:** välj *AI-native LFS: last working kernel, text console* i GRUB. Du får en textkonsol. Logga in och rulla tillbaka:

```bash
ai-snapshot list
sudo ai-snapshot rollback <id>     # den lpkg tog före uppdateringen
sudo reboot
```

Räddningskerneln har inga moduler, för de togs bort med den gamla kerneln. Skärm, tangentbord och disk är inbyggda, men wifi, ljud och skrivbordet fungerar inte i den. Den är till för att rulla tillbaka, inte för att arbeta i.

Raden har kvar `resume=` med avsikt. Om datorn låg i viloläge till disk måste kerneln se det: annars ligger det sparade minnet kvar i swap och skulle läsas in vid nästa start, ovanpå en disk som har ändrats.
