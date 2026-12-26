# Installation: avbild, live-USB och installationsprogrammet

LFS byggs inte på en egen partition, utan i en **avbildsfil** på byggdatorn (Pop!_OS). När systemet är byggt blir avbilden ett **live-USB-minne**. Från det startar laptopen det riktiga LFS-systemet med COSMIC, och där installeras det på den inbyggda disken med ett grafiskt program.

```
Pop!_OS                          USB-minne                        Laptopens disk
lfs.img  --(lfs-avbild.sh usb)-->  AI-native LFS (live)  --(installera)-->  AI-native LFS
bygget i chroot                  prova på riktig hårdvara          raderar Pop!_OS
```

Fördelar jämfört med att bygga på en partition:

- Pop!_OS behöver inte krympas, och ingenting behöver flyttas när det tas bort. Installationen raderar hela disken och gör en ny layout.
- Du provar systemet på riktig hårdvara innan något raderas. Minnet är skrivbart, så det du ändrar och installerar på det finns kvar till nästa start.
- Minnet blir räddningsminne efteråt: det är samma system, med samma verktyg (btrfs, lpkg, agenten).
- Samma kod gör både minnet och installationen (`ai-install`). Den är provad i sin helhet på loop-diskar (`agent/tests/test_installer.py`): byggt system → live-USB → installation från live-USB:n.

## Det här behövs

- Ett **USB-minne på minst 64 GB**, gärna USB 3 eller snabbare. Systemet med COSMIC, Rust och agenten tar 20–40 GB.
- **200 GB ledigt** på Pop!_OS för avbildsfilen. Filen är gles, så den tar bara så mycket plats som bygget använder.
- På Pop!_OS: `sudo apt install btrfs-progs dosfstools`. sfdisk, wipefs och lsblk finns redan, i util-linux.

## 1. Avbildsfilen

```bash
sudo tools/lfs-avbild.sh skapa ~/lfs.img          # 200G om inget annat anges
export LFS=/mnt/lfs                                # som i boken, 2.6
```

Skriptet gör ett btrfs i filen med samma subvolymer som installationen: `@`, `@home` och `@snapshots`. I `@` gör det `var/log` och `var/cache`. Sedan monteras `@` på `$LFS`. Efter en omstart av Pop!_OS monterar du igen med `sudo tools/lfs-avbild.sh montera ~/lfs.img`, och sedan gör du bokens chroot-steg (7.3–7.4) igen. `sudo tools/lfs-avbild.sh avmontera` avmonterar allt under `$LFS`, chroot-monteringarna också.

Hela bygget, fas 1–7 i [bygglistan](bygglista.md), görs i chroot i avbilden. Några saker skiljer sig från bokens partition:

- **fstab och GRUB (bokens 10.2 och 10.4) hoppar du över.** Bygg GRUB-paketet, men kör inte `grub-install`. `ai-install` skriver fstab och `grub.cfg` med rätt UUID och PARTUUID för den disk det installerar på.
- **`systemctl enable --now` går inte i chroot**, eftersom systemd inte körs där. Recepten och `install-agent.sh` känner igen det: de slår på enheterna utan att starta dem.
- **Det som är unikt för en maskin görs vid första starten.** Det gäller `machine-id`, agentens ACP-hemlighet (`ai-firstboot`) och SSH-värdnycklarna. API-nyckeln sparar du med `ai-set-key` efter installationen.

## 2. Live-USB-minnet

Stoppa i minnet och ta reda på dess namn med `lsblk` (till exempel `/dev/sda`):

```bash
sudo tools/lfs-avbild.sh usb ~/lfs.img /dev/sda
```

Allt på minnet raderas. Du får frågan två gånger: skriptet vill ha `JA`, och `ai-install` vill ha disken angiven två gånger (`--disk` och `--erase`). En disk som har något monterat vägras, och det gör Pop!_OS egen disk också. Det tar några minuter. Gör om det varje gång du vill prova bygget på riktigt. Avbilden ändras inte av det.

`ai-install live` gör följande:

| Steg | Vad |
|---|---|
| Partitioner | EFI (1 GiB, FAT32) och btrfs (`ai-live`) med resten. Ingen swap: zram räcker på minnet |
| Kopia | `btrfs send/receive` från en skrivskyddad snapshot av avbildens `@`, så att kopian är exakt den byggda. `var/lib/flatpak` och `nix` följer med, `var/log` och `var/cache` (lpkg:s cache) blir nya och tomma. Bokens `/sources` och `/tools` tas inte med |
| Generalisering | `machine-id` blir tom (inte `uninitialized`: då slår systemd på alla enheter som finns, även sshd). SSH-värdnycklar, systemd:s slumpfrö och credential-nyckel, agentens hemligheter (`/etc/ai/credentials/*`) och `/etc/ai/client/goose-secret` tas bort. root låses |
| Live-användaren | `live` med lösenordet `live`, i grupperna wheel, ai-users, audio, video, input, render med flera |
| sudo och polkit | `live` får allt utan lösenord: den som har minnet i handen äger systemet (`/etc/sudoers.d/10-ai-live`, `/etc/polkit-1/rules.d/49-ai-live.rules`) |
| Inloggning | greetd loggar in `live` i COSMIC direkt (`[initial_session]` i `/etc/greetd/cosmic-greeter.toml`). När du loggar ut kommer inloggningsskärmen |
| Installationsprogrammet | Startar av sig självt (`/etc/xdg/autostart/ai-installer.desktop`) och finns i programmenyn |
| Skärmlås och vila | Av på minnet (`/usr/share/cosmic/com.system76.CosmicIdle`), så att skärmen inte låser sig och datorn inte somnar mitt i installationen. Efter installationen gäller COSMIC:s vanliga tider |
| GRUB | LFS-systemets egen `grub-install --removable` i chroot. Den lägger GRUB i `EFI/BOOT/BOOTX64.EFI`, som varje UEFI startar utan startpost. Kernelraden är `root=PARTUUID=<minnets rot> rootwait` |
| Manifestet | Allt som lades till står i `/usr/share/ai-live/manifest.json`, och greeterns konfiguration sparas i original. Installationen tar bort och återställer efter det |

Kerneln hittar roten på minnet utan initramfs, eftersom xHCI, USB-lagring (även UAS) och SCSI-disk är inbyggda ([kernel.md](kernel.md)).

## ISO-filen: samma minne utan eget bygge

`tools/iso` bygger hela systemet utan handpåläggning, med bokens egna kommandon och bygglistans avvikelser, och gör en `.iso`-fil av det. Då slipper du bygga i en vecka innan du kan prova systemet på laptopen. Så byggs filen: [tools/iso/README.md](../tools/iso/README.md).

En färdig fil finns bland [releaserna](https://github.com/felixarvid2/LFS/releases). Hämta alla delar till samma mapp och kör `bash ihop.sh`.

Skriv filen till ett USB-minne på minst 32 GB. **Allt på minnet raderas.** Ta reda på namnet med `lsblk` först:

```bash
sudo dd if=ai-native-lfs.iso of=/dev/sdX bs=4M conv=fsync status=progress
```

Popsicle i Pop!_OS och balenaEtcher går lika bra. Fortsätt sedan med [steg 3](#3-starta-från-minnet).

- Provad i qemu 2026-12-26: start från minnet till COSMIC, installation med det grafiska programmet på en tom disk, start från disken utan minnet, inloggning och [prova-lfs.sh](../tools/provning/prova-lfs.sh).
- Provad på laptopen 2026-12-26, från minnet: startar till COSMIC, och `prova-lfs.sh` hittar båda grafikkorten, wifi-kortet, Bluetooth, ljud, TPM och batteri. Två rader blev `FEL` på grund av fel i skriptet, som är rättade i repot men inte i ISO-filen v0.1.0. Installerad på laptopens disk samma dag: startar från disken, och alla punkter om installationen (B9) är ok.
- I v0.1.0 saknar kerneln AMD:s mikrokod ([kernel.md](kernel.md#firmware)). Processorn kör då den som BIOS har med sig.
- Bakgrundsbilderna är två egna, enkla. `lpkg upgrade` byter dem mot COSMIC:s.
- Den lokala modellen (`llama-cpp`) och Firefox följer inte med. Firefox hämtas med Flatpak.
- Filen innehåller samma sak som `lfs-avbild.sh usb` lägger på ett minne. Vid första starten växer roten till hela minnet (`ai-live-grow.service`), så det du ändrar och sparar ligger kvar.
- Repot finns i `/usr/src/ai-native-lfs`, med provskripten i `tools/provning`.
- Filen går inte att bränna på en skiva eller lägga i en virtuell cd-läsare: utan initramfs hittar kerneln bara roten på en disk. I en virtuell maskin kopplar du in den som disk, med UEFI.
- Ventoy fungerar inte, av samma skäl. Skriv filen direkt till minnet.

## 3. Starta från minnet

Stäng av laptopen, stoppa i minnet, starta och tryck **F12** för startmenyn. Välj USB-minnet. Secure Boot ska vara av ([bygglistan, fas 0](bygglista.md#fas-0--förberedelser)). Pop!_OS på disken rörs inte.

Du hamnar i COSMIC som `live`. Lösenordet, om du loggar ut eller använder konsolen, är `live`. Ett tomt lösenord fungerar inte, eftersom PAM i BLFS vägrar tomma lösenord. Allt fungerar som i det installerade systemet, bara långsammare på ett USB-minne. Gå igenom [att-prova.md](att-prova.md#b-på-lfs-systemet) här, så långt det går. Wifi som du ansluter till sparas och följer med till installationen.

## 4. Installera

Installationsprogrammet (`ai-installer`, ett COSMIC-program) frågar efter:

1. **Disk.** Disken som minnet sitter på visas men kan inte väljas, och inte heller en disk där något är monterat eller som är mindre än 64 GB.
2. **Du och datorn:** namn, användarnamn (förslag ur namnet), lösenord två gånger, datorns namn och tidszon. Samma regler som `ai-install` kontrollerar, så felen syns innan något körs.
3. **Bekräftelse.** Disken med dess partitioner, och en kryssruta som måste kryssas i innan knappen *Radera och installera* går att trycka på.

Sedan visar det förloppet steg för steg. Programmet gör inget själv. Det kör `pkexec /usr/sbin/ai-install --json run …` och läser en JSON-rad per steg. Lösenordet skickas på stdin, aldrig på kommandoraden, där alla användare kan läsa det.

Samma sak från en terminal på minnet:

```bash
sudo ai-install disks
sudo ai-install plan --disk /dev/nvme0n1
sudo ai-install run --disk /dev/nvme0n1 --erase /dev/nvme0n1 --user felix --fullname "Felix" \
    --hostname legion --password-stdin
```

`ai-install run` gör följande på disken:

| Partition | Storlek | Innehåll |
|---|---|---|
| 1 `EFI` | 1 GiB | FAT32, GRUB i `EFI/BOOT/BOOTX64.EFI` |
| 2 `lfs-swap` | lika stor som minnet (16 GB) | swap för viloläge till disk ([vila.md](vila.md)) |
| 3 `lfs` | resten | btrfs: `@`, `@home`, `@snapshots`, och i `@`: `var/log`, `var/cache`, `var/lib/flatpak` (och `nix` med Nix) |

Därefter:

1. Systemet kopieras från minnet på samma sätt som minnet gjordes. Det som manifestet räknar upp tas bort, och `live` med det. Systemet generaliseras igen.
2. fstab skrivs med UUID: `/`, `/home` och `/.snapshots` med `noatime,compress=zstd`, `/boot/efi` med `umask=0077`, och swap.
3. Datorns namn och tidszon sätts.
4. Din användare skapas i grupperna wheel (sudo), ai-users (agenten), audio, video, input och render. Lösenordet hashas (SHA-512) och sätts med `chpasswd -e`. root förblir låst.
5. GRUB läggs i `EFI/BOOT` med `root=PARTUUID=… resume=PARTUUID=…`, och en UEFI-startpost "AI-native LFS" läggs till med `efibootmgr`.

Medan disken skrivs håller `ai-install` ett lås mot vila, avstängning och stängt lock (`systemd-inhibit --list` visar det).

Allt monteras under en katalog i `/run` som bara root kan läsa. Vid fel avmonteras allt, och bara tomma kataloger tas bort, så ett misslyckat `umount` kan aldrig leda till att ett monterat system raderas.

## 5. Efter installationen

Ta ut minnet och starta om. Vid första starten gör systemd ett nytt `machine-id`, och `ai-firstboot.service` gör agentens ACP-hemlighet (bunden till TPM:en) och SSH-värdnycklarna. Logga sedan in som din användare och gör det här:

```bash
sudo ai-set-key                        # API-nyckeln, bunden till den här maskinens TPM
sudo systemctl enable --now ai-goose
```

Förbered sedan backupdisken ([agent.md](agent.md#säkerhetskopior)) och gå igenom [att-prova.md](att-prova.md#b9-installationen).

## Räddning

Minnet är ett helt system. Om laptopen inte startar: starta från minnet, och montera sedan disken:

```bash
sudo mount -o subvol=@ /dev/nvme0n1p3 /mnt
sudo mount /dev/nvme0n1p1 /mnt/boot/efi
```

Därefter kan du läsa loggarna i `/mnt/var/log/journal` med `journalctl -D`, gå in med `arch-chroot`-liknande bindningar (som bokens kapitel 7.3) eller rulla tillbaka från en snapshot ([agent.md](agent.md#snapshots)). Gör ett nytt minne ur avbilden när du har byggt om mycket, så att räddningsminnet har samma versioner.

## Säkerhet

- Minnet har inga hemligheter: generaliseringen tar bort nycklar och värdnycklar, och root är låst. Men `live` har sudo utan lösenord, och wifi-lösenord som du sparar på minnet ligger där i klartext (NetworkManager). Förvara minnet som en nyckel.
- Installationen frågar två gånger innan den raderar: disken anges två gånger, och programmet kräver kryssrutan. En disk med något monterat vägras alltid, och det gäller disken som det körande systemet ligger på också.
- Lösenordet går aldrig via kommandoraden eller miljön, och det sparas inte. Programmet tömmer fälten när installationen är klar.

## Felsökning

| Det som händer | Trolig orsak |
|---|---|
| `VFS: Unable to mount root fs` vid start från minnet | Kerneln byggdes före raderna för USB-start i `ai-native.config`. Bygg om kerneln (`lpkg install linux`) och gör om minnet |
| `grub>`-prompt | `grub.cfg` hittar inte filsystemet: `search --fs-uuid` med fel UUID. Gör om minnet, eller installera igen |
| `ai-install: … is not a disk` | Fel enhetsnamn. `lsblk` visar diskarna; ange disken (`/dev/sda`), inte en partition |
| `the running system is on it` | Du valde USB-minnet självt |
| `something on it is mounted` | Avmontera (filhanteraren monterar ofta USB-diskar automatiskt) |
| Installationsprogrammet: "not allowed to install" | polkit-regeln för `live` saknas: programmet körs inte från live-minnet |
