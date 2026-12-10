# Provbygge 2026-12-09: goose, sandlådan och kernel 7.3.8

**Det här är inte gjort på LFS.** Det finns inget LFS-system än: laptopen (Lenovo Legion 5 15AHP10) kör bara Pop!_OS 24.04 med kernel 7.1.5. Allt nedan är byggt och provat där, genom `lpkg` med recepten i repot, utan root. Rust 1.99, flex, bison, gawk och huvudfilerna för libelf och OpenSSL låg i en tillfällig katalog. Kerneln är **inte startad**, så att wifi och ljud faktiskt fungerar är inte bekräftat.

## goose 1.62.0 via lpkg

| | |
|---|---|
| Kommando | `lpkg build goose`, sedan `lpkg install` till en tom rot |
| Resultat | Lyckades på första försöket, med receptets `portable-default` |
| Tid | 9 min 50 s med 8 cargo-jobb (kerneln byggdes samtidigt) |
| Minne | Högst 4,6 GB |
| Paket | 32 MB, `/usr/bin/goose` är 168 MB (inte strippad) |
| Länkar mot | bara libc, libm och libgcc_s |

Bygget behövde rustc, cargo, en C-kompilator och nätåtkomst till crates.io. `protoc` behövdes inte.

Binären hämtade ingen modellkatalog från nätet vid start (ingen `model_catalog` skapades), till skillnad från den officiella binären.

## goose i sandlådan

`ai-goose.service` kräver root (användaren `ai`, krypterade credentials), så provet kördes som en tillfällig enhet under användarens egen systemd, med **samma sandlådeinställningar** inlästa rad för rad från enhetsfilen. Binären var den som `lpkg` byggde, startad genom `ai-goose-start`, med en låtsasmodell och en ACP-klient.

| Kontroll | Resultat |
|---|---|
| Inga capabilities, `NoNewPrivs`, seccomp-filter aktivt | Ja |
| `/home` oläsbart, `/usr` och `/etc` skrivskyddade, egen tom `/tmp` | Ja |
| `/dev/log` finns och går att skriva till (trots `PrivateDevices`) | Ja, raden kom fram i journalen |
| `goose serve` startar och svarar på ACP | Ja |
| MCP-servern `systemd` startar, verktygsanrop fungerar | Ja |
| Granskningsraderna (`ai-mcp-systemd: tool=…`) hamnar i journalen under enheten | Ja |
| Modellen erbjuds bara systemd-verktygen och `load_skill` | Ja |

Systemanropsfiltret (`@system-service` utan `@privileged` och `@resources`) störde alltså varken goose eller Python.

Inte provat: körning som användaren `ai` i en riktig systemenhet, `LoadCredentialEncrypted` och `SupplementaryGroups=systemd-journal`.

## Kernel 7.3.8 via lpkg

| | |
|---|---|
| Kommando | `lpkg build linux` (defconfig, `lsmod.txt`, `ai-native.config`, `hardware.config`) |
| Resultat | Lyckades på första försöket, inga varningar |
| Tid | 14 min 9 s med `-j16`, medan goose byggdes samtidigt |
| Kernel | `vmlinuz-7.3.8-ai`, 25 MB med System.map och config |
| Moduler | 200 st, 59 MB |
| Paket | 190 MB, inklusive byggträdet för NVIDIA-modulerna |

### Täcker kerneln laptopens hårdvara?

Varje enhet som har en drivrutin i Pop!_OS i dag slogs upp mot den nya kernelns modullista (`modules.alias`), och de laddade modulerna jämfördes med de byggda.

| Enhet | Drivrutin i nya kerneln |
|---|---|
| Wifi Realtek RTL8852BE (10ec:b852) | `rtw89_8852be`, firmware `rtw89/rtw8852b_fw-2.bin` |
| Ljud AMD ACP (1022:15e2) | `snd_pci_ps`, `snd_sof_amd_acp63`, `snd_sof_amd_acp70`, `snd_pci_acp6x` |
| Ljud HDA, intern, HDMI och NVIDIA | `snd_hda_intel`, codec `snd_hda_codec_alc269` |
| Radeon iGPU | `amdgpu` |
| Lenovo WMI och fläkt | alla sex `lenovo_wmi_*` och `yogafan` |

Av ljudmodulerna som är laddade i dag saknas bara de för andra AMD-generationer (Renoir, Van Gogh, ACP3x/5x), som `hardware.config` medvetet utelämnar. SDCA-stödet är inbyggt i stället för egen modul.

Övriga moduler som är laddade i dag men inte byggs: md RAID, parport, `system76_*`, `qrtr`, `ip_tables`, `rc_core`, `nvme_auth` och NVIDIA (byggs separat med `nvidia-open`).

### En lucka: TPM

Drivrutinen för laptopens TPM (`tpm_crb`) fanns inte med. Den är inbyggd i Pop!_OS-kerneln och syns därför inte i `lsmod.txt`, och `defconfig` har den inte. Utan den binder `systemd-creds` agentens hemligheter bara till värdnyckeln på disken.

Drivrutinen räcker dock inte ensam. systemd i LFS kapitel 8 byggs utan TPM2-stöd, och BLFS nämner tpm2-tss bara som valfritt beroende (extern länk, ingen egen BLFS-sida). Därför står tpm2-tss nu i [bygglistan](bygglista.md) före ombyggnaden av systemd i fas 3. Kontrollera med `systemd-creds has-tpm2` att alla rader är `yes` innan agentens hemligheter skapas.

Tillagt i `hardware.config` efter bygget: `TCG_TPM`, `TCG_CRB`, och dessutom `USB_UAS` och `EXFAT_FS`. Raderna är validerade genom receptets konfigurationssteg (alla 66 symboler hamnar som det står, och inget annat ändras), men **kerneln ovan är byggd utan dem**.

Samma sak kan gälla andra drivrutiner som är inbyggda i Pop!_OS. I jämförelsen av enheter var TPM den enda som saknades.

## Omgång 2, 2026-12-10: med root

### goose med rustc 1.97.1

BLFS 13.1 har Rustc 1.97.1. Här användes uppströms färdiga 1.97.1 (via rustup), inte en egenbyggd BLFS-rustc. Det är samma kompilatorversion.

| | |
|---|---|
| Kommando | `lpkg build goose` med rustc 1.97.1, sedan `lpkg install` |
| Resultat | Lyckades på första försöket |
| Tid | 10 min 44 s med 8 cargo-jobb (kerneln byggdes samtidigt), högst 4,7 GB minne |
| Binär | 168 MB. Kompilatorns commit-id `8bab26f4f` (1.97.1) finns inbäddat i den |

### `ai-goose.service` som riktig systemenhet

Kört med root på laptopen under Pop!_OS (systemd 255): `system/install-agent.sh` och `ai-set-key` precis som i [agent.md](agent.md), med goose-binären ovan och en låtsasmodell som leverantör (`openai-compatible`). Efteråt togs allt bort igen.

| Kontroll | Resultat |
|---|---|
| Enheten startar, inga omstarter | Ja |
| Huvudprocessen kör som `ai`, grupper `ai` och `systemd-journal` | Ja |
| Inga capabilities, `NoNewPrivs`, seccomp-filter aktivt | Ja |
| `api-key.cred` och `goose-secret.cred` skapas krypterade, 0600 root, nyckeln står inte i klartext | Ja |
| `LoadCredentialEncrypted`: API-nyckeln når modellanropet (`Authorization: Bearer …` stämde) | Ja |
| ACP utan hemlighet nekas (401), med `goose-secret` fungerar det | Ja |
| Verktyget `journal` läser systemjournalen (läsrätt via `systemd-journal`) | Ja, raderna för `ai-goose.service` kom tillbaka |
| Granskningsraden (`ai-mcp-systemd: tool=journal args=…`) hamnar i `journalctl -u ai-goose` | Ja |
| Modellen erbjuds bara systemd-verktygen och `load_skill` | Ja |
| Allt agenten skapar under `/var/lib/ai` ägs av `ai` med 0700/0600 | Ja |

Två saker att känna till:

- Hemligheterna krypterades bara med värdnyckeln (`/var/lib/systemd/credential.secret`), som låg på en okrypterad disk. Pop!_OS systemd saknar TPM2-biblioteken (`systemd-creds has-tpm2` gav `-libraries`). På LFS gäller samma sak tills systemd byggs med tpm2-tss.
- `/health` svarar utan hemlighet. Det är avsiktligt i goose och lämnar inte ut något.

### Kerneln ombyggd, och en lucka till

Kerneln byggdes om via `lpkg` med TPM, UAS och exFAT från `hardware.config`: 15 min 17 s, 202 moduler, alla fragmentrader stämmer.

Att känna till om `defconfig`-basen: AppArmor, `TUN` och `BRIDGE` är avstängda. LFS använder inte AppArmor, men VPN och virtuella maskiner med bryggat nät behöver de två andra.

*Åtgärdat efteråt:* en genomgång av vad resten av systemet behöver hittade fler sådana luckor, eftersom en distrokernel har allt detta inbyggt och de därför inte syns i `lsmod.txt`. Det gäller Bluetooth-möss och Bluetooth-tangentbord (`UHID`, `BT_HIDP`), internet via USB från mobilen, VPN, nät för KVM och containrar, spelkontroller, NTFS och USB-seriell. Det står nu i en egen sektion i `ai-native.config` (validerad, och kompilerad på annan maskin). Det är inte provat i en start.

### Start på hårdvaran: 7.3.8-ai på laptopen

7.3.8-ai installerades bredvid Pop!_OS som en engångs-startpost i systemd-boot, utan initrd (`root=PARTUUID=…`), och startades 2026-12-10 med Pop!_OS som användarland. En tjänst mätte läget 50 sekunder efter start. Efteråt togs kerneln bort igen. Skripten och deras utdata finns i [`tools/provning`](../tools/provning/).

| Kontroll | Resultat |
|---|---|
| Kerneln startar utan initrd, roten (ext4 på NVMe) monteras | Ja |
| Skrivbordet (COSMIC på amdgpu) kommer upp | Ja |
| Wifi: `rtw89_8852be`, firmware `rtw8852b_fw-2.bin` laddad | Ja |
| Wifi ansluter till det sparade nätet, 74 nät synliga, signal 77 | Ja |
| Ping till gateway och internet, 0 % förlust | Ja |
| Ljudkort: HDA med codec ALC257 (`snd_hda_codec_alc269`), HDMI via AMD och NVIDIA | Ja, samma tre kort som under Pop!_OS |
| Uppspelning till högtalarna och inspelning från mikrofonen öppnas via ALSA utan fel | Ja |
| Bluetooth-adaptern (`hci0`) finns, inte blockerad | Ja |
| TPM: `tpm0` finns | Ja |
| Lenovo WMI, `yogafan`, `ideapad_laptop` laddade, `platform_profile` läsbar | Ja |
| Misslyckade systemd-enheter vid mättillfället | Inga |
| Laddade moduler | 116 (195 under Pop!_OS) |

Det interna ljudet på den här laptopen går alltså via vanlig HDA (ALC257), inte via AMD ACP/SOF. ACP-drivrutinen laddas men ger inget eget ljudkort, varken här eller under Pop!_OS.

Provljudet (en röst som säger "Front Center") hördes i laptopens högtalare.

**Ett fel hittades: USB-C.** `ucsi_acpi` gav `failed to get usb role switch` och `PPM init failed`. Kerneln saknade `USB_ROLE_SWITCH`, som är inbyggd i Pop!_OS-kerneln och därför inte syns i `lsmod.txt`. Utan den fungerar inte USB-C-portens hantering av roller och laddstatus. Tillagt i `hardware.config` och validerat genom receptets konfigurationssteg, men inte provat i en start.

Övrigt från starten:

- Pop!_OS krypterade växlingsutrymme (dm-crypt, aes-xts) gick att öppna. Kernelns AES-NI-drivrutin tillhandahåller aes-xts själv, så `CRYPTO_XTS` behövs inte för LUKS med standardchiffer.
- NVIDIA-kortet hade ingen drivrutin, som väntat: `nvidia-open` byggdes inte för det här provet.
- ACPI-felen i loggen (`\_SB.PCI0.PB2`, `WLAN._DSM`) är fel i laptopens BIOS och finns likadana under Pop!_OS.

### Kvar

Allt som återstår att prova finns som checklista i [`att-prova.md`](att-prova.md).

- Prova hörlurar, mikrofon och HDMI-ljud.
- Prova USB-C med `USB_ROLE_SWITCH` i kerneln.
- Bygg och prova `nvidia-open` mot 7.3.8-ai på laptopen.
- Göra om alltsammans på LFS när systemet finns.
