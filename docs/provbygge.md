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

### Kvar

- Starta kerneln på laptopen och prova wifi (`iw dev`, anslut) och ljud (`aplay -l`, högtalare, mikrofon, HDMI).
- Prova `ai-goose.service` som riktig systemenhet med root.
