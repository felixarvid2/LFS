# AI-native Linux From Scratch

Ett eget Linux-system byggt från källkod enligt **LFS 13.1-systemd** och **BLFS 13.1**, där en **lokal AI-agent** är en central del av systemet. Agenten kan felsöka, konfigurera nätverk, hantera program och administrera datorn.

Målhårdvara: laptop med AMD Ryzen 7 och Radeon iGPU, NVIDIA RTX 5060 Laptop (8 GB), 16 GB RAM och UEFI.

```
COSMIC (Wayland): startprogram, panel-applet, polkit-dialoger
        │ ACP
goose serve  ──►  provider: Anthropic / OpenAI-kompatibel / lokal llama.cpp (RTX 5060)
        │ MCP
egna MCP-servrar: systemd · packages · network · hardware · snapshot · actions
        │ polkit + riskklasser + btrfs-snapshots
LFS 13.1 + BLFS · Linux 7.3 + NVIDIA open modules · AMD iGPU för skärmen
```

## Innehåll

| Katalog | Innehåll |
|---|---|
| [`docs/bygglista.md`](docs/bygglista.md) | **Börja här.** Hela bygget i rätt ordning, med länkar till LFS, BLFS och GLFS |
| [`docs/installation.md`](docs/installation.md) | Bygget i en avbildsfil, live-USB-minnet och det grafiska installationsprogrammet |
| [`docs/arkitektur.md`](docs/arkitektur.md) | Hur agenten, säkerhetsmodellen och provider-lagret hänger ihop |
| [`docs/kernel.md`](docs/kernel.md) | Kernelval, konfiguration för laptopen, firmware och GRUB med btrfs |
| [`docs/nvidia-hybrid.md`](docs/nvidia-hybrid.md) | AMD och NVIDIA: PRIME offload, grafiklägen (Hybrid, Bara AMD, NVIDIA), strömsparläge, verifiering och felsökning |
| [`docs/lpkg.md`](docs/lpkg.md) | Pakethanteraren `lpkg` och receptformatet |
| [`docs/cosmic.md`](docs/cosmic.md) | Skrivbordet COSMIC: recept, inloggning, uppgradering |
| [`docs/agent.md`](docs/agent.md) | Installera och konfigurera AI-agenten |
| [`docs/brandvagg.md`](docs/brandvagg.md) | Brandväggen: nftables, regeluppsättningen och hur du öppnar en port |
| [`docs/vila.md`](docs/vila.md) | Viloläge till disk: `resume=PARTUUID=` utan initramfs, NVIDIA, och suspend-then-hibernate när locket stängs |
| [`docs/vardag.md`](docs/vardag.md) | Vardagen: vad datorn gör själv (timers och bevakning), vad du gör, och vad du gör när något går fel |
| [`docs/minne.md`](docs/minne.md) | Minnet: zram-swap, systemd-oomd som stänger ett program innan skrivbordet fryser, och `vm.max_map_count` för spel |
| [`docs/flatpak.md`](docs/flatpak.md) | Flatpak och Flathub: program som inte byggs här (Steam, Discord …), Programbutiken och NVIDIA i sandlådan |
| [`docs/containrar.md`](docs/containrar.md) | Andra distributioners paket: distrobox (apt, dnf, pacman i en container med podman utan root) och Nix (nixpkgs per användare) |
| [`docs/natlabb.md`](docs/natlabb.md) | Nätlabb: rita nät och bygg dem på riktigt i kerneln, med agentens hjälp |
| [`docs/att-prova.md`](docs/att-prova.md) | **Checklista:** allt som ska provas på laptopen, nu under Pop!_OS och sedan på LFS |
| `lpkg/` | Pakethanteraren `lpkg` (Python, bara standardbiblioteket) och tester |
| `recipes/` | Recept: `linux`, `linux-firmware`, `wireless-regdb`, `libglvnd`, `libdisplay-info`, `nvidia-open`, `nvidia-utils`, `switcheroo-control`, `gpu-mode`, `mesa-demos`, `vulkan-tools`, `goose`, `shaderc` och `llama-cpp` (den lokala modellen), `just`, `greetd`, `kladd`, skrivbordsprogrammen `lfs-programs` (med `leptonica` och `tesseract`), brandväggen (`libmnl`, `libnftnl`, `nftables`), Flatpak (`pyparsing`, `libostree`, `flatpak`), containrar (`go`, `conmon`, `crun`, `passt`, `catatonit`, `netavark`, `podman`, `distrobox`), `nix`, programmen för Nätlabb (`dnsmasq`, `dhclient`, `frr` med `libyang`, `openvswitch`, `tcpdump`, `iperf3`, `hostapd`, `ppp`, `rp-pppoe`), vardagsinställningarna `desktop-defaults` (minne och btrfs scrub), emoji-typsnittet `noto-emoji`, `desktop-fonts`, muspekarna `adwaita-cursors`, svenska och engelska ordlistor (`hunspell-dicts`), Android-telefoner i filhanteraren (`libmtp`), TPM2-stödet för systemd (`tpm2-tss`), Steams udev-regler för handkontroller (`steam-devices`), `cosmic-applet-ai`, startprogrammet `ai-launcher`, Systempanelen `ai-monitor`, Agentens logg `ai-log`, Programbutiken `ai-store`, AI-appen `loriner`, filhanteraren `stowfold`, terminalen `ai-terminal`, nätlabbet `natlabb`, installationsprogrammet `ai-installer`, COSMIC (`cosmic-*`, `pop-launcher`, `xdg-desktop-portal-cosmic`, metapaketet `cosmic-desktop`) och säkerhetsuppdateringar av LFS-paket (`openssl`, `expat`, `pcre2`, `util-linux`, `vim`, `xz`, `zlib`, `d-bus`, `libffi`, `patch`, `pkgconf`, `shadow`) |
| `agent/` | Python-paketet `ai-agent`: MCP-servrarna för systemd, paket, nätverk, hårdvara, snapshots, omstarter och nätverk (`actions`) och filer och paket (`changes`), snapshot- och ändringshjälparna, hälsokollen, den lokala modellen (`ai-local`), maskering av känslig data, startskriptet för goose, klienten `ai` och pluginet till COSMIC:s launcher. I `agent/cosmic-applet-ai` finns panel-appleten, i `agent/ai-launcher` startprogrammet, i `agent/ai-monitor` Systempanelen, i `agent/ai-log` Agentens logg, i `agent/ai-store` Programbutiken och i `agent/ai-installer` installationsprogrammet (Rust) |
| `tools/kontroll.sh` | Kör alla tester och kontrollerar recepten, skalskripten, systemd-enheterna och udev-reglerna. GitHub Actions kör det vid varje push |
| `tools/blfs-sakerhet.py` | Jämför bygglistans BLFS-paket med säkerhetsmeddelandena, och säger vilka som ska byggas från utvecklingsboken |
| `tools/cosmic/` | `gen-recipes.py` som skapar COSMIC-recepten ur cosmic-epoch, och `install-all.sh` som bygger allt |
| `tools/iso/` | Bygger hela systemet utan handpåläggning och gör ISO-filen: live-system och installation från ett USB-minne ([README](tools/iso/README.md)) |
| `system/` | Systemd-enheter (även hälsokollens timer och notiser och `ai-llm.service` för den lokala modellen), polkit-åtgärder och regler för snapshots, omstarter och ändringar och en sista regel som nekar agenten allt annat, goose-konfiguration, `agent.toml`, `ai-set-key`, launcher-pluginets `plugin.ron` och `install-agent.sh` och `uninstall-agent.sh` |

## Status

| Del | Status |
|---|---|
| `lpkg` (bygga, installera, uppgradera med atomärt utbytta filer och `lpkg upgrade` i beroendeordning, `lpkg upstream` mot uppströms senaste versioner, `lpkg clean` av cachen, ta bort, beroenden, kernel-ombyggnad, git- och git-LFS-källor, snapshot före ändringar) | Fungerar, 38 automatiska tester |
| `ai-agent`: MCP-servrarna för systemd, paket, nätverk, hårdvara, snapshots, omstarter, nätverk och energiprofil (`actions`) och filer och paket (`changes`), snapshot- och ändringshjälparna, ändringsloggen (`ai-changes`), hälsokollen (`ai-health`), säkerhetsmeddelanden från LFS/BLFS (`ai-advisories`), nya BIOS-versioner från Lenovo (`ai-firmware`), installationsmotorn för live-USB:n (`ai-install`), omstartskollen efter uppdateringar (`ai-restarts`), snapshots av `/home` och säkerhetskopior till extern disk (`ai-backup`), brandväggens läge och nåbara portar, skrivare och utskriftskö, Flatpak-program och NVIDIA-tillägget för dem, batteriets laddgräns (`ai-battery-charge`), diskarnas SMART-hälsa (`ai-disk-health`), den lokala modellen (`ai-local`), stående godkännanden (`ai-approvals`), maskering av känslig data, konfiguration, startskript för goose, klienten `ai` och launcher-pluginet | Fungerar, 401 automatiska tester (snapshot-testerna mot ett riktigt btrfs-filsystem, polkit-reglerna i node), som GitHub Actions kör på Python 3.14 (LFS 13.1) och 3.12. Ändringshjälparen är provad mot riktig polkit och mot goose med en låtsasmodell. MCP-servern är provkörd över stdio |
| Kernel 7.3.11 och NVIDIA 620.85.02 | Byggda med `lpkg` tillsammans, och startade i qemu. **Inte provade på laptopen än.** Föregångaren 7.3.8: byggd med `lpkg` och **startad på laptopen** (med Pop!_OS som användarland): wifi, ljudkort, Bluetooth, TPM och Lenovo-drivrutinerna fungerar. USB-C krävde en rad till i `hardware.config`. `nvidia-open` laddades och `nvidia-smi` visade RTX 5060 (2026-12-11). Se [`docs/provbygge.md`](docs/provbygge.md) |
| Receptet för `libglvnd` | Byggt och installerat med `lpkg` (rökprov) |
| Recepten för `linux`, `linux-firmware`, `nvidia-*` och `switcheroo-control` | Kontrollsummor verifierade, och byggda med `lpkg` i en container. **Inte byggda på målhårdvaran än** |
| Grafiklägena `gpu-mode` | Hybrid, Bara AMD och NVIDIA. Byggt med `lpkg`. 15 tester mot en påhittad laptop. *Bara AMD* provat med riktig udev på vår kernel 7.3.8 i qemu, med två låtsaskort: kortet försvinner, kommer inte tillbaka vid en omskanning, och får vara kvar om det är det enda. **Inte provat med ett NVIDIA-kort än**: varken strömmen eller läget NVIDIA ([nvidia-hybrid.md](docs/nvidia-hybrid.md#grafiklägen)) |
| Wifi-reglerna `wireless-regdb` | Byggt med `lpkg`. Provat med riktig udev på vår kernel 7.3.8 i qemu, med ett låtsat wifi-kort: kerneln godkänner signaturen, landet blir SE av tidszonen, och 5 GHz går från passivt till fullt. **Inte provat med laptopens kort** |
| Räddningskerneln (`kernel-good` i `desktop-defaults`, och posten i GRUB) | Tjänsten provad med riktig systemd i qemu, och menyn med riktig GRUB från en btrfs-volym: posten startar rätt kernel, och syns bara när den finns. **Inte provad på laptopen** ([kernel.md](docs/kernel.md#räddningskerneln)) |
| Receptet för `goose` | Version 1.62.0. Byggt och installerat med `lpkg` på laptopen under Pop!_OS, se [`docs/provbygge.md`](docs/provbygge.md), och på LFS i ISO-bygget |
| COSMIC 1.12.0 (`tools/cosmic`, `cosmic-*`, `greetd`, `just`) | Recepten skapade ur cosmic-epoch. Alla komponenter utom bakgrundsbilderna är provbyggda med `lpkg` i en container, och `just`, `cosmic-comp` och `cosmic-greeter` även på laptopen. Se [`docs/cosmic.md`](docs/cosmic.md#provbyggt). Skrivbordet startar i qemu från ISO-filen: inloggning, panel, docka och program på svenska. **Inte provat på laptopen än** |
| ISO-filen (`tools/iso`) | LFS 13.1, BLFS-paketen i bygglistan och alla recept byggda utan handpåläggning. Startar i qemu med UEFI till COSMIC, och det grafiska installationsprogrammet installerar på en tom disk som sedan startar utan minnet. De flesta av böckernas testsviter är hoppade över. **Inte provad på laptopen än** ([installation.md](docs/installation.md#iso-filen-samma-minne-utan-eget-bygge)) |
| Installationen: `ai-install`, `tools/lfs-avbild.sh`, `ai-installer` | Hela kedjan provad på loop-diskar i en container: avbild → live-USB → installation från live-USB:n, med riktiga sfdisk, mkfs, btrfs send/receive och useradd. grub-install och vfat bara kontrollerade till sina argument (containerns kernel saknar vfat). Installationsprogrammet: byggt med `lpkg` (`--locked`), 8 enhetstester, sidorna fotograferade i weston. **Inte provat på laptopen än** ([installation.md](docs/installation.md)) |
| Panel-appleten `cosmic-applet-ai` | Byggd med `lpkg` i en container. 8 enhetstester. `--check` provat mot en riktig `goose serve` med låtsasmodell, och popupen visuellt provad i weston. **Inte provad i COSMIC-panelen än** |
| Startprogrammet `ai-launcher` | Ersätter COSMIC Launcher och pop-launcher. Byggt med `lpkg` (`--locked`) i en container. 44 enhetstester. Kört i den riktiga `cosmic-comp` (utan skärm och grafikkort), även i 2560×1600 med skala 2: sök, starta, kopiera, Alt+Tab, och samtal med godkännanden mot en låtsad goose. **Inte provat på laptopen än** ([agent.md](docs/agent.md#startprogrammet)) |
| Systempanelen `ai-monitor` | Ersätter COSMIC Monitor. Byggd med `lpkg` (`--locked`) i en container. 33 enhetstester. Klickad igenom med mus och tangentbord i weston mot en påhittad laptop (`/sys`, `systemctl`, `nvidia-smi`): sök, avsluta, starta tjänst, fråga agenten. Grafiklägena klickade igenom i den riktiga `cosmic-comp`. **Inte provad på laptopen än** ([agent.md](docs/agent.md#systempanelen)) |
| AI-appen `loriner` | [Eget repo](https://github.com/felixarvid2/rust-harness). Byggd med `lpkg` (`--locked`) i en container. 162 tester. Klickad igenom mot en låtsasmodell: samtal, godkännanden, ändrade filer, git, webbsökning, modellväljare, inställningar, de självständiga agenterna, grupper, webbläsaren och e-posten (mot en egen provserver). **Inte provad på laptopen, i COSMIC eller mot riktiga `goose` och `llama-server` än**, och inte med riktiga konton ([agent.md](docs/agent.md#loriner)) |
| Programbutiken `ai-store` | Ersätter COSMIC Store. Byggd med `lpkg` (`--locked`) i en container. 35 enhetstester. Klickad igenom i weston mot riktiga Flathub: söka, installera, avbryta, uppdatera, ta bort, tillägg, ny källa, utan nät. **Inte provad på laptopen eller i COSMIC än**, och inte med polkit ([flatpak.md](docs/flatpak.md#programbutiken)) |
| Skrivbordsprogrammen `lfs-programs` (skärmbild, bildvisare, urklippshistorik, musik, miniräknare), `leptonica` och `tesseract` | Byggda med `lpkg` (`--locked`) i en container. 79 enhetstester. Klickade igenom i ett nästlat `cosmic-comp` 1.12 i ljust och mörkt läge och i dubbel skala, miniräknaren också genom `ai-launcher`, och ljudet inspelat och mätt genom PipeWire. **Inte provade på laptopen än**: flera skärmar, riktigt ljudkort, notisen och mediatangenterna ([cosmic.md](docs/cosmic.md#skrivbordsprogrammen)) |
| Nätlabbet `natlabb` | [Eget repo](https://github.com/felixarvid2/natlabb). Byggt med `lpkg` (`--locked`) i en container. Nätlabbs riktiga nättester kör på den här kerneln (7.3.10 med båda fragmenten, utan grafikdrivrutiner) i en virtuell maskin: 85 av 87 godkända i 0.8.0 (de två som kräver Docker kördes inte), de 14 nya i 0.9.0 och de 51 som provades om eller var nya i 0.10.0 godkända. Serverprogrammen i de proven, som FRR och Suricata, kom från Ubuntu. På 7.3.11 är de 52 tester som gäller `dnsmasq`, `dhclient`, `frr`, `openvswitch`, `tcpdump`, `iperf3`, `hostapd`, `ppp` och `rp-pppoe` körda med programmen från recepten här, och godkända efter en rättning för RIP ([natlabb.md](docs/natlabb.md#provat)). **Inte provat på laptopen, i COSMIC eller med systemagenten på ett riktigt LFS** ([natlabb.md](docs/natlabb.md)) |
| Agentens logg `ai-log` | Allt agenten har ändrat med ångra, vilka verktyg den använt och stående godkännanden. Byggd med `lpkg` (`--locked`) i en container. 12 enhetstester. Klickad igenom i den riktiga `cosmic-comp` i ljust och mörkt läge: visa skillnad, ångra och spara godkännanden mot den riktiga root-hjälparen, men med en låtsad `pkexec` och påhittad logg. **Inte provad på laptopen eller med polkit än** ([agent.md](docs/agent.md#agentens-logg)) |
| Tidigare versioner av filer (`ai-historyd` och Stowfold) | Provad i en container mot riktiga btrfs-ögonblicksbilder: en användare ser bara sina egna filer, skrivning och andras filer nekas, och användaren `ai` nekas. I Stowfold: visa, jämföra, återställa och ångra. **Inte provad med systemd eller på laptopen än** ([agent.md](docs/agent.md#tidigare-versioner-av-dina-filer)) |
| Filhanteraren `stowfold` och terminalen `ai-terminal` | Egna program från egna repon ([Stowfold](https://github.com/felixarvid2/Linux-file-manager), [ai-terminal](https://github.com/felixarvid2/terminal)), används i stället för COSMIC Files och COSMIC Terminal, som ligger kvar som reserv. Byggda med `lpkg` (`--locked`) i en container. Körda i den riktiga `cosmic-comp` (utan skärm och grafikkort) med skala 2: en mapp öppnas i Stowfold, F4 och Super+T öppnar `ai-terminal`, och agentens panel svarar mot en låtsad goose. Stowfolds panel för agenten (Ctrl+J) är provad i sway mot en låtsad goose, inte mot en riktig modell. 98 tester i Stowfold. COSMIC-komponenterna med de nya förvalen är inte ombyggda, bara deras filer ändrade och provade. **Inte provade på laptopen än** ([cosmic.md](docs/cosmic.md#filhanteraren-och-terminalen)) |
| Brandväggen (`libmnl`, `libnftnl`, `nftables`) | Byggd med `lpkg` i en container. Regeluppsättningen provad i nätverksnamnrymder: stängd som standard, öppnad med en fil i `/etc/nftables.d/`, och stängda reservregler när en fil är trasig. Se [`docs/brandvagg.md`](docs/brandvagg.md). **Inte provad på laptopen** |
| Minnet och tangentbordet (`desktop-defaults`) | Byggt och installerat med `lpkg` i en testrot (enheterna slås på, och oomd hoppas över med ett meddelande när det saknas). zram-skriptet provat i containern: start, en andra start, stopp och reservvägen utan zstd. Scrub-timern slås på när roten är btrfs. Tangentbordsfilen för COSMIC läst med cosmic-comp-config och cosmic-config från samma commit som recepten: utan den blir layouten tom, med den `se`, och användarens egen fil går före. Se [`docs/minne.md`](docs/minne.md). **Inte provat på laptopen** |
| Flatpak (`pyparsing`, `libostree`, `flatpak`) | Byggt med `lpkg` i en container och installerat där: Flathub syns utan nät vid installationen, och `/var/lib/flatpak` blir en egen subvolym. `cosmic-store` är byggd mot den (länkar mot libflatpak och libostree). Se [`docs/flatpak.md`](docs/flatpak.md). **Inte provat på laptopen** |
| distrobox och Nix (`go`, `conmon`, `crun`, `passt`, `catatonit`, `netavark`, `podman`, `distrobox`, `nix`) | Byggt med `lpkg` i en container och provat där. Podman med root (netavark-brygga, catatonit som init) och utan root (pasta, id:n från `ai-subids`). distrobox `create`, `enter`, `stop` och `rm` med en Alpine-låda. Nix i en btrfs-rot: `/nix` som subvolym, `nix-store --verify` och ett bygge i sandlådan som vanlig användare via daemonen. `ai-install` kopierar `/nix` som subvolym (provat på loop-diskar). Se [`docs/containrar.md`](docs/containrar.md). **Inte provat på laptopen** (cgroup v2 med systemd, GPU i lådan, nixpkgs från nätet) |
| Ordlistorna (`hunspell-dicts`) | Byggt med `lpkg`, och `lpkg upstream` känner igen LibreOffices taggar. sv_SE och en_US lästa med spellbook 0.4, samma bibliotek som Kladd: "räksmörgås" godkänns och "dokumnet" ger förslaget "dokument". **Inte provat i Kladd på laptopen** |
| `tpm2-tss` | Version 4.2.3, tarbollen kontrollerad mot underhållarens signatur (nyckeln publicerad i projektets eget repo). Byggt med `lpkg` i en container, bara de bibliotek systemd använder. `udevadm verify` godkänner regeln, bortsett från att `tss` saknas i containern (kroken skapar den). Reservvägen med `groupadd`/`useradd` provad i en testrot. **Inte provat mot laptopens TPM** |
| `libmtp` | Tarbollen kontrollerad mot underhållarens signatur. Byggt med `lpkg` mot libusb 1.0.27, udev-reglerna godkända av `udevadm verify`, och hwdb-filen kompilerad med `systemd-hwdb`. **Inte provat med en telefon** |
| goose-konfigurationen | Provkörd mot goose 1.62.0 (tillägg, godkännandelägen, loggning), se [`docs/agent.md`](docs/agent.md). `ai-goose.service` provad som riktig systemenhet under Pop!_OS |

## Kom igång (utveckling)

```bash
# Tester för lpkg
python3 -m pytest lpkg/tests

# Tester för agentpaketet
python3 -m venv .venv && .venv/bin/pip install -e 'agent[test]'
.venv/bin/python -m pytest agent/tests

# Tester för panel-appleten
(cd agent/cosmic-applet-ai && cargo test --release)

# Tester för Systempanelen
(cd agent/ai-monitor && cargo test --release)

# Tester för Agentens logg
(cd agent/ai-log && cargo test --release)

# Tester för Programbutiken
(cd agent/ai-store && cargo test --release)

# Tester för installationsprogrammet
(cd agent/ai-installer && cargo test --release)
```
