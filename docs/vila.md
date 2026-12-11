# Viloläge till disk (hibernate)

Vanligt viloläge (suspend) håller minnet strömsatt och drar batteri hela tiden. Viloläge till disk sparar minnet på swap-partitionen och stänger av datorn helt. Nästa start fortsätter där du var. Kombinationen `suspend-then-hibernate` är det man brukar vilja ha på en laptop: först vanligt viloläge, och efter en stund sparas allt och strömmen bryts.

Det är valfritt och kräver ett par steg för hand. Gör det när systemet i övrigt fungerar.

## Förutsättningar

Allt detta finns redan:

- **Kernel:** `CONFIG_HIBERNATION=y`, och NVMe är inbyggd (`CONFIG_BLK_DEV_NVME=y`). Kerneln hittar då swap-partitionen själv vid start, utan initramfs.
- **Swap-partitionen** (`lfs-swap`, lika stor som minnet), som installationen gör ([installation.md](installation.md)). zram används aldrig för viloläge: systemd väljer en riktig swap-enhet.
- **Secure Boot avstängt** (bygglistan fas 0). Med Secure Boot låser kerneln viloläget (lockdown).
- **NVIDIA:** `nvidia-utils` sätter `NVreg_PreserveVideoMemoryAllocations=1` och `NVreg_TemporaryFilePath=/var/tmp`, och `nvidia-hibernate.service` sparar grafikminnet före viloläget. `/var/tmp` behöver lika mycket ledigt utrymme som grafikminnet som används, högst 8 GB.

## Peka ut swap-partitionen

Kerneln läser parametern `resume=` långt innan något filsystem är monterat. Utan initramfs förstår den **inte** `UUID=`, bara partitionens GPT-id (`PARTUUID=`), partitionens namn (`PARTLABEL=`) eller ett enhetsnamn (`block/early-lookup.c`). Använd `PARTUUID`, som inte ändras om diskarna byter ordning:

```bash
swapon --show                              # vilken partition som är swap, till exempel /dev/nvme0n1p3
blkid -s PARTUUID -o value /dev/nvme0n1p3
```

`ai-install` skriver redan `resume=PARTUUID=<id>` på `linux`-raden i `/boot/grub/grub.cfg`. Kontrollera att id:t stämmer, eller lägg till det om `grub.cfg` är skriven för hand:

```
linux /@/boot/vmlinuz-ai root=PARTUUID=<rot-PARTUUID> rootwait rootflags=subvol=@ ro resume=PARTUUID=<id>
```

Starta om och kontrollera:

```bash
cat /sys/power/resume        # major:minor för swap-partitionen, inte 0:0
cat /sys/power/disk          # [platform] eller [shutdown] är valt
```

## Prova

Spara ditt arbete först. Om något går fel startar datorn som vanligt, och det som inte var sparat är borta.

```bash
systemctl hibernate
```

Datorn stängs av. Starta den: GRUB, sedan läser kerneln tillbaka minnet, och skrivbordet är som du lämnade det. Fungerar det inte, titta i `journalctl -u systemd-hibernate.service` och `journalctl -k | grep -i -e PM: -e hibernat` (lägg till `-b -1` om datorn startade om i stället för att fortsätta), eller fråga agenten.

## Locket och strömknappen

När `systemctl hibernate` fungerar kan logind använda det. Agenten får skriva båda filerna med servern `changes`. Be till exempel: "Stäng av datorn helt två timmar efter att jag stängt locket."

`/etc/systemd/logind.conf.d/50-lid.conf`:

```ini
[Login]
HandleLidSwitch=suspend-then-hibernate
```

`/etc/systemd/sleep.conf.d/50-hibernate.conf`:

```ini
[Sleep]
HibernateDelaySec=2h
```

Ändringarna gäller efter nästa omstart. Med laddaren i stannar datorn kvar i vanligt viloläge om du hellre vill det: `HandleLidSwitchExternalPower=suspend`.

## När batteriet tar slut

UPower varnar vid 20 % och 5 %. Vid 2 % gör den sitt `CriticalPowerAction`, som är `HybridSleep` som standard: minnet skrivs till swap-partitionen och datorn somnar. Tar batteriet slut i viloläget startar datorn från disken med allt kvar.

- **Utan fungerande viloläge på disk** prövar UPower nästa åtgärd i listan, och till sist stängs datorn av. Det som inte var sparat är då borta. Ännu ett skäl att göra `resume=` ovan.
- Nivåerna ändras i `/etc/UPower/UPower.conf` (`PercentageLow`, `PercentageCritical`, `PercentageAction`), som BLFS installerar. Starta om `upower.service` efteråt.
- **Med laddgräns** ([agent.md](agent.md#batteriet)) slutar batteriet ladda vid till exempel 80 %. Panelen visar då 80 % med laddaren i, och det är meningen. Nivåerna ovan räknas fortfarande av hela batteriet.
