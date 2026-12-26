# Att prova på laptopen

Allt som är byggt eller skrivet men **inte provat på riktig hårdvara** samlas här. Det som är provat i en container (Ubuntu 24.04, ingen GPU, ingen riktig systemd som PID 1) räknas inte som provat på laptopen.

Bocka av en punkt när den har gått igenom. Utdata läggs i `tools/provning/resultat-*.txt`. Läs filen innan du pushar den: den kan innehålla nätverksnamn, IP-adresser och enhetslistor. Fungerar något inte, skriv vad som hände under punkten eller i [`provbygge.md`](provbygge.md).

Den första delen går att göra nu under Pop!_OS. Den andra delen kräver att LFS-systemet finns: på USB-minnet eller installerat ([installation.md](installation.md)).

## Förberedelse

Agenten behövs i en venv för flera av proven:

```bash
cd ~/LFS && git pull
python3 -m venv /tmp/aivenv && /tmp/aivenv/bin/pip install './agent[test]'
```

Kör pip-raden igen efter varje `git pull`. Venv:en har en kopia av agenten, och proven för nya delar (som A17–A19) behöver de nya modulerna.

## A. Nu, under Pop!_OS

### A1. Kernel 7.3.8-ai med den senaste konfigurationen

**Receptet är nu 7.3.11** (2026-12-25), med NVIDIA 620.85.02 och nya rader för containrar, VPN och Nätlabb i konfigurationen. Resultaten nedan gäller 7.3.8 med 620.73.04. Provskripten installerar 7.3.11. En äldre provkernel tas bort med `sudo KV=7.3.8-ai bash ta-bort-kernel.sh`.

- [ ] 7.3.11-ai startar, och wifi, ljud, Bluetooth och `nvidia-smi` (620.85.02) fungerar som med 7.3.8

Kerneln startade 2026-12-10 (se [`provbygge.md`](provbygge.md)), men konfigurationen har ändrats sedan dess. Bygg om med `lpkg build linux`, installera med `tools/provning/installera-kernel.sh` och starta om en gång.

- [x] Wifi, Bluetooth och ljudkort hittas som förut (`resultat-kernel.txt` skrivs av sig själv)
  - 2026-12-11: som förut: `rtw89_8852be` ansluten utan paketförlust, `hci0`, ALC257 med uppspelning och inspelning. UCSI-felet från förra starten är borta med `USB_ROLE_SWITCH=y`.
- [ ] Hörlurar: ljud ut, och byte mellan högtalare och hörlurar när kontakten sätts i
  - 2026-12-11: inte provat (hoppades över).
- [x] Inbyggd mikrofon och headsetmikrofon (`arecord -l`, spela in några sekunder)
  - 2026-12-11: båda spelade in och hördes vid uppspelning.
- [ ] HDMI-ljud till en extern skärm
  - 2026-12-11: inte provat.
- [x] Webbkameran (`uvcvideo`): `ls /dev/video*` visar den, och den ger bild, till exempel med `ffplay /dev/video0` eller på en videosamtalssida i webbläsaren
  - 2026-12-11: `uvcvideo`, `/dev/video0` och `/dev/video1`, bild togs.
- [ ] USB-C: laddning, data och skärm (`USB_ROLE_SWITCH` med flera)
  - 2026-12-11: laddning fungerar (`ucsi-source-psy-USBC000:001` online, `typec` port0 med partner). Data och skärm inte provade.
- [ ] Bluetooth-tangentbord eller mus (HID)
  - 2026-12-11: inte provat.
- [ ] Mobil som USB-modem (`rndis_host`, `cdc_ncm`)
  - 2026-12-11: inte provat.
- [ ] USB-C-docka eller USB-nätverksadapter med kabel (`r8152` eller `ax88179_178a`)
  - 2026-12-11: inte provat.
- [x] Play/paus-knappen på Bluetooth-hörlurar styr uppspelningen (`uinput`)
  - 2026-12-11: MOMENTUM 4 anslutna, AVRCP-enheten finns och `uinput` är laddad.
- [ ] Handkontroll (`xpad`, `hid_playstation` eller motsvarande)
  - 2026-12-11: 8BitDo Ultimate 2C hittas av `xpad` som `js0`, men om knapparna fungerade är inte bekräftat ("vet ej").
- [ ] USB-sticka med NTFS (`mount -t ntfs3`)
  - 2026-12-11: inte provat.
- [x] Bygget skriver `linux: building in microcode amd-ucode/microcode_amd_fam19h.bin`. Skriver det i stället att filen saknas är Pop!_OS-filerna troligen komprimerade (`ls /usr/lib/firmware/amd-ucode/`), och då är det väntat. Efter omstart: `journalctl -k -b | grep -i microcode` visar revisionen
  - 2026-12-11: `linux: building in microcode amd-ucode/microcode_amd_fam19h.bin`. Bygget tog 29 min (samtidigt med llama.cpp), 260 moduler, alla 214 fragmentrader stämmer.
- [x] Tillbaka till Pop!_OS-kerneln efter nästa omstart; ta bort med `ta-bort-kernel.sh`

### A2. NVIDIA mot 7.3.8-ai

Bygg `nvidia-open` mot det kernelpaket du startar ([`nvidia-hybrid.md`](nvidia-hybrid.md)).

- [x] Modulerna laddas: `lsmod | grep -E '^(nvidia|amdgpu|nouveau)'` visar nvidia\* och amdgpu, ingen nouveau
  - 2026-12-11: `nvidia`, `nvidia_modeset`, `nvidia_drm`, `nvidia_uvm` och `amdgpu`, ingen nouveau. Byggda med `KVER=7.3.8-ai lpkg build nvidia-open` (1 min). Modulen var redan laddad före provets `modprobe`, trots `modprobe.blacklist` på kommandoraden: något i Pop!_OS laddar den uttryckligen.
- [x] `nvidia-smi` visar RTX 5060
  - 2026-12-11: `nvidia-smi` 620.73.04 från lpkg-paketet `nvidia-utils`: RTX 5060, 40 °C, P8, 5 W.
- [ ] Kortet sover när det inte används: `runtime_status` blir `suspended` efter någon minut
  - 2026-12-11: **inte bekräftat.** `runtime_status` var `active` efter 180 s med `power/control=auto`. Troligen ett fel i provet och inte i drivrutinen: Pop!_OS egna `nvidia-smi` 595.104.02 anropade modulen gång på gång (`NVRM: API mismatch` i loggen) och `nvidia-persistenced` 595 misslyckades. Måste provas om på LFS-systemet (B5), där användarland och modul har samma version.
- [x] Ingen frysning med `nvidia_drm modeset=1 fbdev=1`
  - 2026-12-11: `modeset=Y fbdev=Y`, cosmic-comp levde kvar och sessionen gick att använda.

### A3. MCP-servrarna mot riktig hårdvara

```bash
/tmp/aivenv/bin/python tools/provning/prova-mcp.py > tools/provning/resultat-mcp.txt
```

- [x] `hardware`: alla PCI-enheter, båda GPU:erna med `runtime_status`, temperaturer, batteri, radio och `platform_profile`
  - 2026-12-10: 43 PCI-enheter, båda GPU:erna (NVIDIA `suspended`, AMD `active`), 8 temperaturgivare och fläktvarvtal, batteri, radio och `platform_profile`. Enhetsnamnen saknades först: `pci.ids` ligger i `/usr/share/misc` på Pop!_OS. Servern letar nu på båda ställena.
- [x] `network`: wifi-gränssnittet, anslutningen och grannät, **utan** lösenord eller MAC-adresser i utdata
  - 2026-12-10: fungerar, 62 grannät utan namn. **MAC-adressen läckte** via DHCP-klientidentifieraren (`01:` + MAC) i `device_details`. Rättat: hårdvaruadresser inne i värden maskas nu som `[MAC]`, med test. Grannlistan är tom om NetworkManager inte har skannat nyligen (servern startar ingen egen skanning).
- [x] `packages`: svarar att lpkg-databasen saknas (Pop!_OS har ingen), utan att krascha

### A4. Snapshots med riktig polkit

```bash
sudo bash tools/provning/prova-snapshot.sh
```

Skriptet rör inte roten. Det provar på en btrfs-fil på en loop-enhet och tar bort allt efteråt.

- [x] De 23 testerna går igenom som root
- [x] polkit svarar ja för `ai` och nej för dig
- [x] `ai-snapshotd` skapar en snapshot åt `ai`, nekar dig och nekar `delete`
- [x] `resultat-snapshot.txt` skrivs och inget ligger kvar (`id ai`, `/etc/polkit-1/rules.d/50-ai-snapshot.rules`, `losetup -a`)
  - 2026-12-10: Pop!_OS saknar `btrfs-progs`, och `apt install` bygger om startavbilden. Provet kördes därför med `btrfs` och `mkfs.btrfs` uppackade ur paketet och tillfälligt lagda i `/usr/sbin` (koden letar bara i systemkatalogerna).

### A4b. Skrivande verktyg med riktig polkit

```bash
sudo bash tools/provning/prova-actions.sh
```

Skriptet startar inte om något riktigt, bara två provenheter som inte gör något. Allt tas bort efteråt.

- [x] polkit säger ja (0) för `ai` att starta om NetworkManager, bluetooth, cups och systemd-resolved
- [x] polkit säger nej (1) för `ai` om dbus, polkit, logind, gdm, `display-manager`, `ai-goose`, getty och `user@`, och om `stop`, `start` och `reload`
  - 2026-12-11: första körningen gav 0 för `gdm.service`: den saknades i `AI_DENIED_UNITS`. `gdm*.service` är tillagd i `50-ai-actions.rules`, och andra körningen gav 1.
- [x] Du får 2 (lösenord) och inte 0 för samma omstart, om du inte nyss har angett lösenordet
- [x] NetworkManager: `ai` får `network-control` och `wifi.scan`, men inte `enable-disable-network` eller `settings.modify.system`
- [x] `99-ai-deny.rules`: `ai` får 1 för UDisks montering, avstängning via logind och att ställa klockan, medan du får 2 eller 0. Flatpaks `metadata-update` ger inte 1 för `ai`
- [x] `systemctl restart` som `ai` lyckas för `lfs-prov-dummy.service` och nekas för `ai-prov-dummy.service`, och `stop` nekas
- [x] MCP-verktyget `restart_service` som `ai` lyckas för provenheten och nekar dbus med kommandot att köra själv
  - 2026-12-11: första körningen föll på att `ai` inte får läsa regelfilen i repot under `/home` (0750). Skriptet ger nu `ai` en kopia i sin tillfälliga katalog.

### A4c. Ändringar i `/etc` med riktig polkit

```bash
sudo bash tools/provning/prova-changes.sh
```

Skriptet ändrar inget i den riktiga `/etc`. Hjälparen körs som root mot en kopia i en tillfällig katalog, och polkit-regeln tas bort efteråt.

- [x] polkit säger ja (0) för `ai` att ändra drop-ins i `logind.conf.d` och NetworkManagers `conf.d`, och `/etc/bluetooth/main.conf`. Den säger också ja till att installera `kladd`
- [x] polkit säger nej (1) för `ai` om `logind.conf`, sudoers, `/etc/ai`, PAM, `/etc/systemd/system`, udev, `/etc/hosts`, en sökväg med `..`, och om att installera `linux`, `nvidia-open` och `goose`
- [x] Du får 2 (lösenord) och inte 0, om du inte nyss har angett lösenordet
- [x] Hjälparen, frågad av `ai`:
  - [x] ändrar `main.conf` och skapar `logind.conf.d/50-ai.conf`
  - [x] nekar sudoers
  - [x] ångrar ändringen, så att `#AutoEnable=true` är tillbaka
  - [x] `ai-changes` listar alla tre ändringarna
- [x] Samma ändring frågad av dig nekas av polkit
- [x] Utan btrfs-snapshots och med `require_snapshot = true` nekas ändringen, och filen är orörd
- [x] Med agenten installerad (A5): kör `install-agent.sh` igen och sätt `require_snapshot = false` i `/etc/ai/agent.toml`, eftersom Pop!_OS inte har snapshot-layouten. Be sedan `ai` att begränsa journalen till 500 MB:
  - [x] `ai` frågar, och efter `y` finns `/etc/systemd/journald.conf.d/*.conf`
    - 2026-12-11: agenten (DeepSeek) skapade `/etc/systemd/journald.conf.d/50-max-use.conf` med `SystemMaxUse=500M` efter `y`. Den ville sedan starta om `systemd-journald`, nekades av `actions` och gav kommandot att köra själv.
  - [x] `sudo ai-changes show <id>` visar diffen, och `journalctl -u 'ai-changes@*'` visar anropet
    - 2026-12-11: diffen visas, och journalen har `ai-changesd: … op=create target=/etc/systemd/journald.conf.d/50-max-use.conf`.
  - [x] be `ai` ångra: filen är borta. Sätt tillbaka `require_snapshot = true`
    - 2026-12-11: `undo_change` tog bort filen, och `ai-changes list` visar båda posterna. `require_snapshot = true` är tillbaka.
- [x] `install_package`: be `ai` installera `just`. Det är ett litet Rust-bygge. Följ det med `journalctl -u 'ai-lpkg-*' -f`, och se att `package_job` säger `finished`. Om du inte vill installera något på Pop!_OS kan du hoppa över punkten
  - 2026-12-11: byggdes i `ai-lpkg-just-20261211-112345.service` (52 s, 1,8 GB), `package_job` sa `success`, och hälsokollen kördes efteråt (`OnSuccess=`). Pop!_OS saknar `/usr/bin/lpkg`, recepten i `/usr/src` och cargo i systemets `PATH`, så provet gjordes med ett tillfälligt omslag för `lpkg`. `just`, omslaget och lpkg-databasen är borttagna igen.

### A5. Agenten med riktig modell

`prova-agent.sh` provade systemenheten med en låtsasmodell. Nu ska det göras med en riktig leverantör, med nyckeln sparad med `ai-set-key`.

- [x] `sudo system/install-agent.sh` går igenom, och du hamnar i gruppen `ai-users` (logga ut och in)
  - 2026-12-11: gick igenom på Pop!_OS, med goose (lpkg-bygget) i `/usr/local/bin`. Leverantör: DeepSeek som `openai-compatible`, `model = "deepseek-flash"`, `base_url = "https://api.deepseek.com"`, `base_path = "chat/completions"`. Skriptet varnar för att `/.snapshots` saknas, och `ai-home-snapshot.timer` och `ai-backup.timer` slås på fast Pop!_OS har ext4. Det finns inget avinstallationsskript.
- [x] `ai "vilka tjänster har misslyckats?"` svarar, och verktygsanropen syns i `journalctl -u ai-goose`
  - 2026-12-11: svarar på svenska via DeepSeek. `tool=failed_units` och `tool=system_state` syns i journalen. Med `mode = "approve"` frågar den också före läsande verktyg, och utan terminal nekas verktyget med "refused: no terminal or notification to ask in".
- [x] En fråga som kräver ett skrivande verktyg frågar `Allow once? [y/N]`, och `n` stoppar den
  - 2026-12-11: provat av användaren med "starta om cups". Journalen visar `tool=restart_service` och `restarted cups.service: active/running`. Frågan lyder numera `Allow? [y] once, [a] always, [N] no:`.
- [x] Ctrl+C avbryter ett pågående svar
- [x] Svara `a` på en fråga: nästa gång körs verktyget utan fråga, också efter `sudo systemctl restart ai-goose`
- [x] `sudo ai-approvals` visar verktyget som ALWAYS ALLOWED, och `sudo ai-approvals ask <verktyg>` får goose att fråga igen
- [x] Utan gruppen `ai-users` får du ett tydligt fel och inte en stacktrace
  - 2026-12-11: som `nobody`: `ai: cannot read /etc/ai/client/goose-secret: you are not in the group 'ai-users'.` med raden om `usermod`, exitkod 1, ingen stacktrace.
- [x] Med `mode = "smart_approve"` i `/etc/ai/agent.toml`: `create_snapshot` frågar först, `list_snapshots` gör det inte
  - 2026-12-11: `list_snapshots` kördes utan fråga, `create_snapshot` frågade och stoppades med `n`. Läget är återställt till `approve`.
- [x] Avinstallera, eller låt den ligga kvar om allt fungerar
  - 2026-12-11: ligger kvar på Pop!_OS, mot DeepSeek.
  - [ ] Senare, när du vill bli av med agenten på Pop!_OS: `sudo system/uninstall-agent.sh --purge`. Efteråt ger `systemctl list-units 'ai-*'` och `ls /etc/polkit-1/rules.d/ | grep ai` ingenting, och `id ai` säger att användaren inte finns. Goose i `/usr/local/bin` och appleten tar du bort själv

### A6. Startprogrammet i Pop!_OS COSMIC

Kräver A5: `ai` i `PATH` och hemligheten i `/etc/ai/client`.

```bash
mkdir -p ~/.local/share/pop-launcher/plugins/ai
cp system/pop-launcher/ai/plugin.ron ~/.local/share/pop-launcher/plugins/ai/
```

- [x] Super, skriv `ai hej`: en rad "Ask the AI agent" visas med frågan
  - 2026-12-11: bekräftat av användaren på Pop!_OS COSMIC, mot DeepSeek.
- [x] Enter öppnar `cosmic-term` med frågan, och svaret kommer där
- [x] Vanliga sökningar påverkas inte
- [ ] **Notisen:** när agenten vill köra ett verktyg visas en notis med *Allow once*, *Always allow* och *Deny*
  - [ ] ett klick på en knapp svarar, och terminalen visar `(answered in the notification: …)`
  - [ ] ett svar i terminalen stänger notisen
  - [ ] visar COSMIC:s notiser knapparna? Om inte: anteckna det här

### A7. COSMIC-recepten

Alla recept utom `cosmic-wallpapers` är provbyggda i en container (se [`cosmic.md`](cosmic.md#provbyggt)). På laptopen är bara de nedan provade.

- [x] `lpkg fetch cosmic-wallpapers` hämtar riktiga bilder via git-LFS från GitHub, inte pekarfiler
  - 2026-12-10: `lpkg fetch` klonar bara repot (3 s). LFS-objekten hämtas vid `lpkg build`, som gav 7 JPEG och 4 PNG (16 MB), inga pekarfiler. Ett bygge utan nät efter `fetch` fungerar alltså inte för det här paketet.
- [x] Minst `cosmic-comp` och `cosmic-greeter` byggs med lpkg på laptopen (tid och minne noteras)
  - 2026-12-10, rustc 1.97.1, 16 trådar, Pop!_OS med 27 `-dev`-paket från apt i stället för BLFS-biblioteken. Alla tre byggde på första försöket och installerades med lpkg i en tom rot: `just` 52 s (0,8 GB), `cosmic-comp` 5 min 8 s (3,1 GB), `cosmic-greeter` 2 min 52 s (1,8 GB). Binärerna är inte startade.

### A8. Panel-appleten i Pop!_OS COSMIC

Kräver A5: agenten igång och du i `ai-users`. Appleten är provbyggd och provad mot `goose serve` i en container, och popupen är bara sedd i weston (se [agent.md](agent.md#appleten-i-cosmic-panelen)).

```bash
sudo apt install libxkbcommon-dev
bash tools/provning/prova-applet.sh    # bygger, provar --check, installerar i /usr/local
```

- [x] Skriptet går igenom: bygget, enhetstesterna, `--check` och en fråga med svar (läs `resultat-applet.txt` innan du pushar den)
  - 2026-12-11: bygge 76 s med rustc 1.97.1, 10 enhetstester, `--check` ansluter, och en fråga besvarades via DeepSeek (godkännandet nekades som det ska). Installerad i `/usr/local`.
- [x] *Inställningar → Skrivbord → Panel → Applets → Lägg till*: "AI agent" finns och hamnar i panelen
  - 2026-12-11: bekräftat av användaren på Pop!_OS COSMIC, mot DeepSeek.
- [ ] Ikonen är en pratbubbla när agenten är redo
- [x] En fråga i popupen: svaret visas medan det skrivs, och verktygsanropen syns som egna rader
- [ ] **Godkännande** med en fråga som kräver ett skrivande verktyg (till exempel "starta om cups"):
  - [x] kortet visar verktyget och argumenten, med *Allow once*, *Always allow* och *Deny*
  - [ ] *Deny* stoppar verktyget, och *Allow once* kör det
  - [ ] *Always allow* visar `sudo ai-approvals ask …`, och `sudo ai-approvals` visar verktyget som ALWAYS ALLOWED. Ångra efteråt
  - [ ] med popupen stängd: ikonen blir ett frågetecken och en notis säger att agenten väntar
- [ ] *Stop* avbryter ett långt svar
- [ ] Ny konversation tömmer popupen, och agenten minns inte den förra
- [ ] `sudo systemctl restart ai-goose`: ikonen visar ingen kontakt en stund, och sedan ansluter appleten igen med en notering
- [ ] Långa svar: texten bryts, popupen rullar till slutet, och å, ä och ö syns rätt
- [ ] Popupen hamnar på skärmen och följer temat (mörkt och ljust)
- [ ] Ta bort: `bash tools/provning/prova-applet.sh --remove`, och ta bort appleten ur panelen

### A9. Hälsokollen och dess notiser

Kör som ditt vanliga konto i skrivbordet, med venv:en från Förberedelse. Notisdelen kräver att du är med i `ai-users` (A5). Skriptet sparar ingenting i systemet, och notisen kommer från en exempelrapport i en tillfällig katalog.

```bash
bash tools/provning/prova-health.sh
```

- [x] Enhetstesterna går igenom
  - 2026-12-11: först föll `test_every_check_runs_here`: kontrollen `new_configs` kraschade med `PermissionError` när en vanlig användare kör den och `/var/lib/ai` (0700) finns. Rättat (`_visible`), med test.
- [x] De riktiga kontrollerna ger inga `FEL`-rader. Stämmer fynden med laptopen? Jämför med `systemctl --failed` och `df -h /`. Batteriet: info-fyndet syns bara om det rymmer under 70 % av ursprunglig kapacitet
  - 2026-12-11: fynden stämmer med laptopen: brandväggen av (Pop!_OS kör inte nftables), snapshots saknas (ext4), provprogrammet från A19 som oomd stängde, ingen säkerhetskopia. `coredumpctl` saknas på Pop!_OS. Pop!_OS saknar också `notify-send`; `libnotify-bin` installerades med apt för notisprovet.
- [x] En notis "prova-health: a sample problem" visas med knapparna *Ask the agent* och *Dismiss*
  - 2026-12-11: bekräftat av användaren på Pop!_OS COSMIC, mot DeepSeek.
  - [x] *Ask the agent* öppnar en terminal med `ai`, som får frågan (kräver A5 och A6)
  - [ ] Info-fyndet gav ingen notis
- [x] Andra körningen säger `nothing new` och visar ingen notis
- [x] Med agenten installerad (A5): `sudo systemctl start ai-health` och sedan `ai-health`. `systemctl list-timers ai-health.timer` visar nästa körning
  - 2026-12-11: 5 fynd, 0 misslyckade kontroller, nästa körning om en timme. `ai-home-snapshot.service` misslyckas varje timme på ext4 och blev ett fynd; `ai-home-snapshot.timer` och `ai-backup.timer` är därför avstängda på Pop!_OS. Rättat: `install-agent.sh` slår numera bara på dem när btrfs-layouten finns, och stänger av dem annars.
- [ ] Med appleten (A8): appleten visar fynden överst i popupen och ikonen blir en varningstriangel. Starta en provenhet som misslyckas: `sudo systemd-run --unit=prov-fel false`, och sedan `sudo systemctl start ai-health`. Inom en minut visas den, och *Ask* skickar frågan. Ta bort den efteråt med `sudo systemctl reset-failed prov-fel`
- [ ] Notisen kommer av sig själv efter `sudo systemctl start ai-health` (`ai-health-notify.path`). Kontrollera med `systemctl --user status ai-health-notify.path`

### A10. Den lokala modellen på RTX 5060

llama.cpp med Vulkan är provbyggt med lpkg i containern, men utan grafikkort. Skriptet bygger på samma commit som receptet, i `~/.cache/ai-prov`, och installerar ingenting i systemet.

```bash
sudo apt install cmake ninja-build glslc libvulkan-dev spirv-headers
bash tools/provning/prova-local.sh            # Qwen3.5-9B, hämtar 5,7 GB första gången
```

- [x] Bygget går igenom (cirka 5–15 minuter)
  - 2026-12-11: 568 s, samtidigt som kernelbygget gick.
- [x] `ai-local` väljer NVIDIA-kortet (`Vulkan1` eller liknande), inte Radeon-iGPU:n
  - 2026-12-11: `Vulkan1` (RTX 5060); `Vulkan0` är Radeon 780M.
- [x] Modellen hämtas och sha256 stämmer
- [x] `llama-bench`: tokens per sekund. Skriv in siffrorna här: pp512 = 1365 ± 126, tg128 = 43,8 ± 0,1 (Pop!_OS, drivrutin 595.104.02)
- [x] Svaret på svenska är begripligt
  - 2026-12-11: första körningen gav ett tomt svar: modellen resonerar före svaret, och provets 400 tokens tog slut i resonemanget. Med 2500 kom svaret efter 16 s (693 tokens), begripligt men med stavfel ("DNS-forespöken"). **Räkna med 15–40 s per svar när modellen resonerar.**
- [x] Verktygsanropet blir `unit_status({"unit": "bluetooth.service"})` eller liknande, och inte `INGET`
  - 2026-12-11: `unit_status({"unit":"bluetooth"})`, 3 s.
- [x] `nvidia-smi`: minnet räcker (under 8 GB med 32k kontext)
  - 2026-12-11: 6264 MiB av 8151, 55 W under körning.
- [x] Efter stoppet står kortet i `suspended` (det kan ta en stund)
  - 2026-12-11: `active` 15 s efter stoppet, `suspended` inom en minut. Skriptet lämnade först servern igång (det dödade bara skalet runt den); rättat med `exec`.
- [x] Med agenten installerad (A5), efter `install-agent.sh` igen:
  - [x] kopiera bygget, som är statiskt: `sudo install -m755 ~/.cache/ai-prov/llama/build/bin/llama-server /usr/bin/`
  - [x] `sudo install -Dm644 ~/.cache/ai-prov/models/Qwen3.5-9B-Q4_K_M.gguf /var/lib/ai-llm/models/Qwen3.5-9B-Q4_K_M.gguf`
  - [x] `sudo ai-local on`: `ai-llm.service` startar i sandlådan med kortet, och `ai-local status` säger `ok`
    - 2026-12-11: `ai-llm.service` aktiv i sandlådan, `llama-server on 127.0.0.1:8080: ok`, 6288 MiB grafikminne.
  - [x] `ai "vilka tjänster har misslyckats?"` svarar via den lokala modellen och använder verktygen
    - 2026-12-11: svar på svenska efter 55 s inklusive godkännandet, `tool=failed_units` i journalen, `provider=local model=qwen3.5-9b`.
  - [x] slå av wifi och fråga igen: det fungerar fortfarande
    - 2026-12-11: med `nmcli radio wifi off` och utan nätkontakt: samma fråga besvarades.
  - [x] `sudo ai-local off`: tillbaka till Claude, och `ai-llm` är stoppad
    - 2026-12-11: tillbaka till leverantören (DeepSeek här), `ai-llm` stoppad.
- [ ] Med `reasoning = "off"` (standard sedan provet, även när raden saknas i din `agent.toml`; kör pip-raden och `install-agent.sh` igen): `sudo ai-local on` och samma fråga om misslyckade tjänster. Hur många sekunder tog svaret nu, och använde den fortfarande `failed_units`? Fråga också något svårare, till exempel "varför startar inte bluetooth?" med tjänsten avstängd: gissar den, eller läser den loggen? Blir svaren för dåliga: sätt `reasoning = "on"` och anteckna det här
- [ ] Ta bort: `rm -rf ~/.cache/ai-prov`, och `/usr/bin/llama-server` om du kopierade den

### A11. Säkerhetsmeddelanden från LFS/BLFS

Kör som ditt vanliga konto, med venv:en från Förberedelse. Kör först pip-raden i Förberedelse igen, så att kommandot `ai-advisories` finns. Skriptet hämtar meddelandena till en tillfällig katalog och jämför dem med en tillfällig lpkg-databas med alla LFS 13.1-paket. Ingenting installeras.

```bash
bash tools/provning/prova-advisories.sh
```

- [x] Enhetstesterna går igenom
- [x] Hämtningen från linuxfromscratch.org går igenom, och nästan alla meddelanden har en version (i containern 2026-12-10: 161 meddelanden, 6 utan version)
  - 2026-12-11: 169 meddelanden, 6 utan version, hämtat på 4,5 s.
- [ ] Träffarna är rimliga. Kontrollera några mot <https://www.linuxfromscratch.org/advisories/> (Version 13.1). Ett nybyggt 13.1 ska till exempel träffas av expat, openssl och vim
  - 2026-12-11: expat, openssl och vim träffas, liksom pcre2, util-linux, zlib med flera. Inte jämfört för hand mot webbsidan.
- [x] Hälsokollen gör ett fynd per paket. Critical och High är `problem`

### A12. Omstartskollen

Kör som ditt vanliga konto, med venv:en från Förberedelse. Kör först pip-raden i Förberedelse igen, så att kommandot `ai-restarts` finns. Skriptet frågar efter sudo-lösenordet för steg 3 och 4. Ingenting installeras. Kör det gärna direkt efter en `apt upgrade`, då finns det något att hitta.

```bash
bash tools/provning/prova-restarts.sh
```

- [x] Enhetstesterna går igenom
- [x] Steg 2 säger `OK: hittad i …`: programmet som hade det gamla biblioteket laddat hittas
- [x] Steg 3: med sudo hittas tjänster, inte bara dina egna program. Stämmer råden? Jämför med `sudo needrestart -b` om du har det
  - 2026-12-11: inget kör utbytta filer just nu, varken som användare eller root. `needrestart` finns inte installerat, så ingen jämförelse.
- [x] Steg 4: sandlådan från `ai-restarts.service` ger samma enheter och `complete=True`
- [x] Läs `tools/provning/resultat-restarts.txt` innan du pushar den

### A13. Snapshots av /home och säkerhetskopior

Kör som ditt vanliga konto, med venv:en från Förberedelse (pip-raden igen, för `ai-backup`). btrfs-testerna körs med sudo på två små filsystem i loop-enheter. Dina diskar rörs inte.

```bash
sudo apt install btrfs-progs
bash tools/provning/prova-backup.sh
```

- [x] Steg 2: alla btrfs-tester går igenom med Pop!_OS kernel, inga `SKIPPED`. Där skickas en kopia först helt och sedan inkrementellt till "disken", och en fil hämtas tillbaka ur en snapshot av /home. Symlänker som planterats på "disken" och i hemkatalogen vägras, och en oregistrerad disk får ingen kopia. Monteringen använder `nosymfollow`, som kräver kernel 5.10
  - 2026-12-11: 45 tester som root, inga hoppades över. `btrfs-progs` 6.6.3 uppackat ur paketet och lagt tillfälligt i `/usr/sbin`, som i A4. Ett test (`test_send_keeps_file_names_out_of_the_state`) föll när `btrfs` saknades; det hoppas nu över.
- [x] Inga loop-enheter kvar efteråt

### A14. Brandväggen

Kör som ditt vanliga konto. Regeluppsättningen från receptet laddas i två tillfälliga nätverksnamnrymder med en virtuell kabel emellan. Pop!_OS egen brandvägg rörs inte.

```bash
sudo apt install nftables iproute2
bash tools/provning/prova-brandvagg.sh
```

- [x] Alla rader säger `OK` (i containern 2026-12-10 med nft 1.0.9: alla utom ping, som saknades där)
- [x] Efteråt: `ip netns list` är tom

### A15. Recepten mot uppströms

Kör var som helst, utan sudo. Det hämtar bara taggar och kataloglistor.

```bash
python3 lpkg/lpkg.py --recipes recipes upstream --all
```

- [x] Inga `unknown` (i containern 2026-12-10: inga, nio recept var efter uppströms)
  - 2026-12-11: inga `unknown`. 6 av 67 recept är efter uppströms: goose 1.63.0, libostree 2026.7, llama-cpp b13186, nvidia-open och nvidia-utils 620.85.02, vim 9.2.1514.

### A16. Skrivare

Kräver CUPS. Pop!_OS har det från början.

```bash
tools/provning/prova-skrivare.sh
```

Skriptet lägger till en tillfällig kö mot en adress där ingen skrivare finns, stoppar den och tar bort den igen. Det rör inte dina riktiga skrivare, men det frågar efter sudo. Resultatet hamnar i `tools/provning/resultat-skrivare.txt` och innehåller namnen på dina skrivare.

- [x] Skriptet säger OK på båda raderna
- [ ] `printers` (via `ai-mcp-hardware` eller agenten) listar dina riktiga skrivare med rätt läge
  - 2026-12-11: inga skrivare är inlagda på laptopen (`lpstat`: No destinations added), så det finns inget att lista.

### A17. Batteriets laddgräns

Kräver att `ideapad_laptop` är laddad (`lsmod | grep ideapad`), vilket den är i Pop!_OS.

```bash
tools/provning/prova-batteri.sh
```

Skriptet läser laddläget, slår på sparläget (`long-life`) med en tillfällig inställningsfil och sudo, läser det igen och ställer tillbaka det som det var. `/etc/battery-charge.conf` rörs inte. Resultatet hamnar i `tools/provning/resultat-batteri.txt`.

- [x] Kärnan visar `charge_types` på `BAT0` (Linux 6.17 eller senare), eller `conservation_mode` på äldre kärnor
  - 2026-12-11: Pop!_OS 7.2.15 har båda: `charge_types` (`[Fast] Standard Long_Life`) och `conservation_mode`. Agenten använder `charge_types`.
- [x] Skriptet säger OK på båda raderna
- [ ] Med sparläget på och laddaren i stannar laddningen vid ungefär 80 % (kolla `capacity` efter en stund)

### A18. Diskhälsa (SMART)

Kräver smartmontools: `sudo apt install smartmontools`.

```bash
tools/provning/prova-disk.sh
```

Skriptet läser diskarna två gånger med sudo: som vanlig root, och i sandlådan från `system/systemd/ai-disk-health.service` via `systemd-run`. Det skriver ingenting till diskarna. Resultatet hamnar i `tools/provning/resultat-disk.txt` och innehåller diskens modell men inget serienummer. Sandlådans del är inte provad i containern, som saknar systemd och riktiga diskar.

- [x] Skriptet säger OK på båda raderna (som root och i sandlådan)
- [x] Raden för `/dev/nvme0` visar modellen, `used … %`, `written … TB`, temperatur och timmar, och värdena stämmer med `sudo smartctl -a /dev/nvme0`
  - 2026-12-11: WD PC SN7100S 512 GB: used 0 %, 4,6 TB skrivet, 30 °C, 49 h. Samma värden som `smartctl -a`. Sandlådan läste disken utan fel.
- [x] Hälsokollen ger inga fynd för en frisk disk
- [ ] Säger sandlådan nej: vilket fel står det? (`DeviceAllow` eller en capability som saknas)
- [ ] På LFS-systemet efter `lpkg install desktop-defaults`: `systemctl list-timers 'btrfs-scrub*'` visar nästa scrub, och `sudo systemctl start btrfs-scrub@-.service` går klart utan fel (`sudo btrfs scrub status /`)

### A19. Minnet: systemd-oomd och zram

Kör i den grafiska sessionen, utan sudo. Pop!_OS behöver systemd-oomd: `sudo apt install systemd-oomd` om skriptet säger att det inte körs.

```bash
tools/provning/prova-minne.sh
```

Skriptet visar PSI, swap och zram, och vilka `app-*.service` COSMIC har startat. Sedan skapar det en egen slice med 200 MB minne och utan swap, och kör ett Python-program som fortsätter att ta minne tills systemd-oomd stänger det (högst 150 sekunder). Resten av systemet påverkas inte. Resultatet hamnar i `tools/provning/resultat-minne.txt`.

- [x] Program som startats från dockan eller app-biblioteket syns som `app-<id>@….service` i `app.slice`
- [x] Skriptet säger OK på raden om systemd-oomd (`Result=oom-kill`)
  - 2026-12-11: `oom-kill` efter 24 s. `systemd-oomd` installerades med apt för provet och togs bort igen efteråt. Pop!_OS har redan zram (14,9 GB, zstd, prioritet 1000).
- [x] Skriptet säger OK på raden om hälsokollen
- [ ] På LFS-systemet efter `lpkg install desktop-defaults`: `zram-swap status` visar zram med `zstd` och prioritet 100, och `oomctl` visar `system.slice` och användarnas slices

### A20. Firmware-uppdateringar (fwupd)

Pop!_OS har fwupd. Svaren avgör om LFS-systemet ska få ett recept för fwupd: Lenovo lägger ut BIOS för Legion som Windows-program, men LVFS kan ha firmware för SSD:n, Secure Boot-listan (dbx) och tillbehör.

```bash
fwupdmgr refresh
fwupdmgr get-devices > tools/provning/resultat-fwupd.txt
fwupdmgr get-updates >> tools/provning/resultat-fwupd.txt 2>&1
```

Läs filen innan du pushar den: den innehåller serienummer, ta bort dem.

- [x] Vilka enheter listar `get-devices` som uppdaterbara (UEFI, SSD, annat)?
  - 2026-12-11: uppdaterbara: System Firmware (UEFI), UEFI dbx, två "UEFI Device Firmware", SSD:n (WD SN7100S), fingeravtrycksläsaren (FTCS0038) och webbkameran. LVFS har firmware bara för två av dem: System Firmware och dbx.
- [x] Finns det uppdateringar i `get-updates`?
  - 2026-12-11: en: Secure Boot dbx 20230501 → 20260707. System Firmware har redan den senaste på LVFS. Inget för SSD:n, kameran eller fingeravtrycksläsaren.
- **Senare samma dag:** "System Firmware" i LVFS är en annan modell (N7506, versioner 7–14) som delar ESRT-id `be248459-…` med laptopen (version 1931694128). Därför sa fwupd "senaste version". LVFS har alltså ingen BIOS för 83M0. Lenovos katalog `download.lenovo.com/catalog/83M0_Win11.xml` har den: RGCN36WW från 2026-09-24, med CVE-2026-6726 och -6727.
- **Beslut 2026-12-11:** inget fwupd-recept. `ai-firmware` bevakar Lenovos katalog i stället, se [vardag.md](vardag.md#firmware) och A21. dbx gör ingen skillnad med Secure Boot avstängt.

### A21. BIOS-bevakningen (`ai-firmware`)

```bash
cd ~/LFS && git pull && /tmp/aivenv/bin/pip install './agent[test]'
cat /sys/class/dmi/id/sys_vendor /sys/class/dmi/id/product_name /sys/class/dmi/id/bios_version
AI_FIRMWARE=/tmp/fw.json /tmp/aivenv/bin/ai-firmware fetch
```

- [ ] `product_name` är `83M0` och `bios_version` har formen `RGCN..WW`. Står det något annat: anteckna det här, för då hittar `ai-firmware` inte katalogen eller kan inte jämföra versionerna
- [ ] `ai-firmware fetch` visar din version och Lenovos senaste (RGCN36WW eller nyare). Har du en äldre: "update available" med CVE-numren
- [ ] Stämmer det med [Lenovos supportsida](https://pcsupport.lenovo.com/) för Legion 5 15AHP10?
- [ ] Efter `install-agent.sh` igen: `systemctl list-timers ai-firmware.timer` visar nästa körning, och `sudo systemctl start ai-firmware` följt av `ai-health` visar fyndet "BIOS update … available" om du har en äldre BIOS

## B. På LFS-systemet

**Från live-minnet, innan något installeras.** Starta datorn från ISO-filen ([installation.md](installation.md#iso-filen-samma-minne-utan-eget-bygge)) och kör det här i en terminal:

```bash
bash /usr/src/ai-native-lfs/tools/provning/prova-lfs.sh
```

Skriptet ändrar ingenting. Det kontrollerar det i B1–B10 som ett program kan läsa av och skriver `ok`, `FEL` eller `-` med punkten det hör till. Kör det igen efter installationen: då kontrollerar det också att inget av live-minnet är kvar.

| Går att prova från minnet | Vänta till efter installationen |
|---|---|
| B1: wifi, ljud, Bluetooth, USB-C, vila när locket stängs | B1: swap-partitionen, räddningskerneln |
| B2: TPM. B3: agenten, med `sudo ai-set-key` | B2–B3: nyckeln igen, för den följer inte med |
| B5: grafiken, NVIDIA-kortet och extern skärm | B5: grafiklägena |
| B6: skrivbordet och programmen. B7: Flatpak. B10 | B4: snapshots. B5b: viloläge till disk. B9 |

### B1. Start och filsystem

- [ ] GRUB startar från btrfs-subvolymen `@`, via symlänken `/@/boot/vmlinuz-ai`
- [ ] `cat /proc/cmdline` visar `root=PARTUUID=…` och `rootwait`, och efter installationen står posten "AI-native LFS" först i `efibootmgr`
- [ ] `swapon --show` visar LFS-swap med negativ prioritet, efter zram
- [ ] Efter en kerneluppgradering med `lpkg upgrade` startar den nya kerneln utan att `grub.cfg` ändrats (`uname -r`)
- [ ] `findmnt /`, `/home` och `/.snapshots` visar `@`, `@home` och `@snapshots`
- [ ] `sudo ai-snapshot check` säger att layouten är rätt, utan `note:`-rader om `/var/log` och `/var/cache`
- [ ] `findmnt -no OPTIONS /` visar `noatime`, `compress=zstd:3`, `ssd` och `discard=async`
- [ ] `sudo btrfs subvolume list -o /` visar `@/var/log` och `@/var/cache` (och `@/var/lib/flatpak` efter fas 6)
- [ ] Wifi, ljud, Bluetooth och USB-C som i A1
- [ ] `journalctl -k -b | grep -i microcode` visar att mikrokoden lästes tidigt ([kernel.md](kernel.md#firmware))
- [ ] Sleep och väckning (lock stängt och öppnat)
- [ ] `nmtui` ansluter till wifi från konsolen, utan skrivbordet
- [ ] `systemd-cryptenroll --help` och `/usr/lib/systemd/systemd-cryptsetup` finns (systemd byggdes efter cryptsetup)
- [ ] `cryptsetup benchmark` visar aes-xts med siffror, inte "N/A" (`CRYPTO_XTS` i kerneln)
- [ ] `cat /sys/devices/system/cpu/amd_pstate/status` säger `active`, och `cpupower frequency-info` eller `cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver` visar `amd-pstate-epp`
- [ ] Räddningskerneln ([kernel.md](kernel.md#räddningskerneln)): logga in på skrivbordet och vänta tre minuter. `systemctl status kernel-good` är `active (exited)`, och `cmp /boot/vmlinuz-good /boot/vmlinuz-ai` säger ingenting
- [ ] Starta om och välj *last working kernel, text console* i GRUB: en textkonsol med svenskt tangentbord, inloggning och `ai-snapshot list` fungerar
- [ ] `iw reg get` visar `country SE` ([kernel.md](kernel.md#wifi-landets-regler)), och wifi på 5 GHz är minst lika snabbt som under Pop!_OS

### B2. TPM och hemligheter

- [ ] `systemd-creds has-tpm2` svarar `yes` (systemd byggt med tpm2-tss)
- [ ] `ls -l /dev/tpmrm0` visar gruppen `tss`, och `getent passwd tss` finns (`lpkg install tpm2-tss` skapade dem före systemd-sysusers)
- [ ] Nycklarna krypteras om med `ai-set-key` och binds till TPM
- [ ] `ai-goose.service` startar efter omstart utan att fråga efter något

### B3. Agenten

- [ ] goose byggt med lpkg och BLFS-rustc
- [ ] `ai-goose.service` startar som `ai` med `LoadCredentialEncrypted` och `SupplementaryGroups=systemd-journal`
- [ ] `systemd`-servern läser journalen inne i sandlådan
- [ ] `network`-servern når NetworkManager över D-Bus som `ai`
- [ ] `hardware`-servern läser `/sys` trots `PrivateDevices`
- [ ] `packages`-servern läser lpkg-databasen skrivskyddat
- [ ] Granskningsraderna (`ai-mcp-*: tool=…`) hamnar i journalen
- [ ] `actions` inne i sandlådan:
  - [ ] "starta om bluetooth" ger en fråga i `ai` och sedan `active/running`
  - [ ] "anslut till <sparat nät>" fungerar
  - [ ] "starta om dbus" nekas med kommandot att köra själv
  - [ ] "byt till energisparläget" ger `power-saver`, och COSMIC:s panel visar samma läge. `performance` finns om `platform_profile` finns (ideapad), annars säger agenten att det saknas. (Provat i container mot power-profiles-daemon 0.21 med riktig polkit: `ai` får byta med regeln, nekas utan den, andra användare nekas.)
  - [ ] anledningen syns i `journalctl -u ai-goose -t ai-mcp-actions`
- [ ] `changes` inne i sandlådan:
  - [ ] en ändring i `/etc/systemd/logind.conf.d/` tar en snapshot först (`ai-snapshot list` visar den som `agent`)
  - [ ] `ai-changes undo <id>` lägger tillbaka filen
  - [ ] `install_package kladd` bygger i `ai-lpkg-kladd-*.service`, och lpkg tar sin egen snapshot före installationen
  - [ ] `ai-changes@.service` klarar sig med sin sandlåda: den skriver i `/etc`, tar snapshots och startar `systemd-run`
- [ ] `99-ai-deny.rules` nekar `ai` det som ingen annan regel tar hand om. Båda ska ge 1 (nekad), inte 2 (lösenordsfråga):
  ```
  sudo -u ai sh -c 'pkcheck --action-id org.freedesktop.udisks2.filesystem-mount --process $$; echo $?'
  sudo -u ai sh -c 'pkcheck --action-id org.freedesktop.login1.power-off --process $$; echo $?'
  ```
  Samma kommando som du själv (utan `sudo -u ai`) ger 2 eller 0, inte 1. `flatpak remote-ls --system --updates` fungerar fortfarande i `ai-flatpak-updates.service` (`systemctl status ai-flatpak-updates`)
- [ ] Den lokala modellen: `lpkg install shaderc llama-cpp` mot BLFS Vulkan och SPIRV-Headers, `sudo ai-local fetch` och `sudo ai-local on` som i A10
- [ ] Hälsokollen:
  - [ ] `ai-health.timer` kör var timme, och `journalctl -u ai-health` visar inga misslyckade kontroller
  - [ ] `coredumpctl` fungerar i sandlådan, och en krasch syns (`sleep 100 & kill -SEGV $!`)
  - [ ] efter en kerneluppdatering med lpkg kommer "Restart to use the new kernel"
  - [ ] be `ai` "är något fel på datorn?": agenten använder `health_check`
- [ ] Säkerhetsmeddelanden:
  - [ ] `/etc/lfs-release` säger `13.1-systemd`, och `sudo systemctl start ai-advisories` hämtar i sandlådan. `ai-health` visar efteråt fynden (`OnSuccess=`)
  - [ ] `systemctl list-timers ai-advisories.timer` visar nästa körning
  - [ ] *Ask the agent* på ett fynd: agenten läser meddelandet med `security_advisories` och föreslår en uppdatering
  - [ ] uppdatera ett LFS-paket enligt boken, kör `lpkg adopt namn version` och sedan `sudo systemctl start ai-health`: fyndet försvinner
- [ ] Säkerhetsuppdateringar med recept (direkt efter att LFS 13.1 är klart):
  - [ ] fynden i `ai-health` säger "Update: sudo lpkg upgrade …" för openssl, expat, pcre2, util-linux, vim, xz, zlib, d-bus, libffi, patch, pkgconf och shadow
  - [ ] `sudo lpkg upgrade --dry-run` listar de tolv (och Python om det finns ett recept)
  - [ ] `sudo lpkg upgrade`: en snapshot före den första installationen, och sist en lista från `ai-restarts` över vad som kör de gamla filerna
  - [ ] under OpenSSL-uppdateringen: en öppen `ssh`-session och NetworkManager fortsätter att fungera
  - [ ] `ls -l /usr/bin/wall /usr/libexec/dbus-daemon-launch-helper`: `root tty` med `-rwxr-sr-x`, och `root messagebus` med `-rwsr-x---`
  - [ ] `/etc/ssl/openssl.cnf.lpkg-new`, `/etc/login.defs.lpkg-new`: dina filer är orörda
  - [ ] logga in i greetd och med `su -` efter shadow-uppdateringen. Byt lösenord med `passwd`
  - [ ] efter en omstart och `sudo systemctl start ai-advisories`: inga fynd kvar utom Python och glibc
  - [ ] be agenten om en uppdatering via *Ask the agent* på ett fynd: `install_package` frågar dig och bygger i `ai-lpkg-*.service`
- [ ] Uppströmsversioner: `sudo systemctl start ai-upstream` hämtar i sandlådan som `ai`, och `ai-health` visar info-fyndet "… recipes behind upstream". Fråga agenten "vilka recept ligger efter?": den använder `upstream_versions`
- [ ] Brandväggen:
  - [ ] `lpkg install nftables` bygger libmnl, libnftnl och nftables. `sudo systemctl start nftables`, och `sudo nft list ruleset` visar reglerna
  - [ ] efter en omstart är den igång före nätverket: `systemctl status nftables`, och `journalctl -b -u nftables -u NetworkManager` visar ordningen
  - [ ] från en annan dator på nätet: ping svarar, men `ssh` och andra portar svarar inte (`nc -zv laptop 22`)
  - [ ] wifi, DHCP (IPv4 och IPv6), DNS, webbläsare, Steam och skrivarutskrift fungerar som förut
  - [ ] `ssh.nft` i `/etc/nftables.d/` och `sudo systemctl reload nftables`: ssh når datorn
  - [ ] skriv ett fel i en fil och kör `reload`: felet syns i `journalctl -u nftables`, och de gamla reglerna gäller
  - [ ] samma fel och en omstart: `nftables.service` är `failed`, `ai-health` säger det, och `sudo nft list ruleset` visar reservreglerna
  - [ ] fråga agenten "vilka portar på datorn kan nås från nätet?": den använder `firewall`
  - [ ] be agenten öppna en port: den föreslår en fil men kan inte skriva den (`changes` vägrar) eller starta om `nftables` (`actions` vägrar)
- [ ] Snapshots av /home och säkerhetskopior:
  - [ ] `systemctl list-timers 'ai-*'` visar `ai-home-snapshot.timer` och `ai-backup.timer`. Efter en timme: `ai-backup` visar en snapshot av /home, och `sudo ai-backup list` listar den
  - [ ] `sudo ls /.snapshots/home` fungerar, men `ls /.snapshots/home` som du ger "Permission denied". Be agenten lista filer där: det går inte
  - [ ] `sudo ai-backup restore <id> ~/någon/fil` lägger `fil.restored-<id>` bredvid, ägd av dig
  - [ ] förbered en USB-disk enligt [agent.md](agent.md#säkerhetskopior), med LUKS. Koppla in, lås upp i COSMIC och kör `sudo ai-backup enroll`. Koppla ur och in igen: kopian startar av sig själv (`journalctl -fu ai-backup`). Hur lång tid tog första kopian, och hur stor var den? …
  - [ ] under en kopia: `stat -c %a /run/ai-backup` säger `700`, och `ls /run/ai-backup/disk` som du ger "Permission denied"
  - [ ] COSMIC monterar inte disken av sig själv efter upplåsningen. Monterar du den i filhanteraren vägrar `sudo ai-backup run` med "mounted at"
  - [ ] ett annat USB-minne formaterat med etiketten `ai-backup`: ingenting kopieras, och felet säger "not the enrolled backup disk"
  - [ ] koppla in igen dagen efter: den andra kopian är inkrementell och går fort
  - [ ] `ai-backup` och `ai-health`: inga fynd om säkerhetskopior. Med en okrypterad disk: info-fyndet "not encrypted"
  - [ ] fråga agenten "när togs min senaste säkerhetskopia?": den använder `backup_status`
  - [ ] dra ur disken mitt i en första kopia. Nästa gång tas den ofullständiga kopian bort och allt kopieras igen
  - [ ] återställ `/home` från disken till en testsubvolym enligt agent.md (utan att skriva över `@home`), och jämför några filer
- [ ] Omstarter efter uppdateringar:
  - [ ] `systemctl status ai-restarts` efter `sudo systemctl start ai-health`: körde först, utan fel. `/run/ai-restarts/report.json` finns
  - [ ] efter OpenSSL-uppdateringen: hälsokollen listar tjänsterna som har det gamla `libcrypto.so.4` laddat, till exempel `sshd.service`. *Ask the agent*: agenten startar om de tjänster den får med `restart_service`, och säger att `sshd` är ditt
  - [ ] efter d-bus-uppdateringen: "Restart the computer to finish the update"
  - [ ] efter agentens `install_package`: hälsokollen körs direkt när jobbet är klart (`journalctl -u ai-health`), alltså `OnSuccess=` fungerar för `systemd-run`
  - [ ] efter en omstart: inga omstartsfynd

### B4. Snapshots på riktigt

- [ ] `ai-snapshot.socket` är aktiv, och agenten skapar en snapshot via `create_snapshot`
- [ ] `journalctl -u 'ai-snapshot@*'` visar `uid=` och `result=ok`
- [ ] Sandlådan i `ai-snapshot@.service` stoppar inte `btrfs subvolume snapshot`
- [ ] Gallringen: fler än 10 agent-snapshots tar bort de äldsta, och dina egna rörs aldrig
- [ ] `ai-snapshot changes <id> /etc` visar en ändring du har gjort
- [ ] `sudo lpkg install <paket>` tar en snapshot först: loggen visar `snapshot … taken`, och `ai-snapshot list` visar den som `lpkg`
- [ ] `install-all.sh` tar en enda snapshot före COSMIC, och inga per paket
- [ ] **Återställning:**
  1. `sudo ai-snapshot create "före prov"`
  2. Ändra något i `/etc`
  3. `sudo ai-snapshot rollback <id>`
  4. Starta om
  5. Kontrollera att ändringen är borta, och att Flatpak-programmen finns kvar (`flatpak list --app`). `rollback` skrev ut `/var/lib/flatpak: its own subvolume, carried over`
  6. Ta bort `@.pre-rollback-*` med `btrfs subvolume delete -R` när allt är bra

### B5. Grafik

Kommandona finns i [`nvidia-hybrid.md`](nvidia-hybrid.md#verifiera).

- [ ] Skärmen drivs av AMD: `glxinfo -B` visar Radeon
- [ ] `prime-run glxinfo -B` visar RTX 5060
- [ ] `vulkaninfo --summary` visar både RADV och NVIDIA
- [ ] `prime-run vkcube` fungerar
- [ ] `switcherooctl list` visar två GPU:er
- [ ] `prime-run` fungerar med både Wayland-program och X11-program via Xwayland
- [ ] Extern skärm via HDMI (reverse PRIME)
- [ ] NVIDIA-kortet sover på batteri: `cat /sys/bus/pci/devices/0000:01:00.0/power/runtime_status` (adressen från `lspci -D | grep -i nvidia`) blir `suspended` inom ett par minuter utan program på kortet. Under Pop!_OS blev det aldrig bekräftat med 620-drivrutinen (A2: Pop!_OS egna `nvidia-smi` 595 väckte kortet hela tiden), men med Pop!_OS 595-drivrutin somnade kortet inom en minut (A10). Står det `active`: `nvidia-smi` och `sudo fuser -v /dev/nvidia*` visar vem som håller det vaket
- [ ] Grafiklägena (`gpu-mode`, se [nvidia-hybrid.md](nvidia-hybrid.md#grafiklägen)). Vänta med dem tills resten av B5 fungerar:
  - [ ] `gpu-mode` visar `hybrid` och kortets adress med drivrutinen `nvidia`
  - [ ] **Nödutgången först:** `sudo gpu-mode set amd`, starta om med `gpu_mode=hybrid` på kernelraden i GRUB. `gpu-mode` visar `hybrid` nu och `amd` efter nästa omstart, och `nvidia-smi` fungerar
  - [ ] **Bara AMD:** starta om. Skrivbordet kommer upp, `lspci | grep -i nvidia` är tomt, och `gpu-mode` visar att porten är i `D3cold`. Står det något annat är kortet inte strömlöst: skriv upp vad
  - [ ] Bara AMD: starten har inte blivit märkbart långsammare (`systemd-analyze`), och `journalctl -b -u systemd-udevd` har inga fel
  - [ ] Bara AMD: effekten på batteri med tomt skrivbord (*Värme och batteri*) jämfört med Hybrid när kortet sover. Skriv upp båda
  - [ ] Bara AMD: stäng locket och öppna det igen. Kortet är fortfarande borta, och skärmen, wifi och ljud fungerar
  - [ ] Bara AMD: vilka portar ger bild till en extern skärm (HDMI, USB-C)?
  - [ ] **NVIDIA:** starta om och logga in. `glxinfo -B` utan `prime-run` visar RTX 5060, och `nvidia-smi` visar `cosmic-comp`
  - [ ] NVIDIA: skrivbordet är mjukt med skärmens högsta uppdateringsfrekvens, en video spelas utan hack, och Firefox och ett X11-program (Steam) fungerar
  - [ ] NVIDIA: logga ut och in, och stäng och öppna locket
  - [ ] Byt läge i *Systempanelen* under *Grafik*: polkit frågar efter lösenordet, *Avbryt* i lösenordsrutan ger inget felmeddelande, och *Starta om…* startar om
  - [ ] `sudo -u ai pkexec /usr/bin/gpu-mode set amd` nekas
  - [ ] Frivilligt: ställ BIOS på "dGPU only" med läget `amd` valt. Datorn ska starta med bild, och `gpu-mode` säga att läget inte gäller. Ställ tillbaka BIOS
- [ ] `lpkg needs-rebuild` påminner om `nvidia-open` efter en kerneluppdatering
- [ ] Hårdvaruavkodning av video: `ffmpeg -hwaccels` listar `vaapi`, och `ffmpeg -v verbose -init_hw_device vaapi=va:/dev/dri/renderD128` (eller `renderD129`) nämner radeonsi för AMD-grafiken
- [ ] Firefox: `about:support` visar `HARDWARE_VIDEO_DECODING` som tillgänglig, och en YouTube-video i 1080p ger låg processorlast (`top`)
- [ ] Frivilligt: `nvidia-powerd` ([nvidia-hybrid.md](nvidia-hybrid.md#dynamic-boost-valfritt)). Den startar utan fel, `nvidia-smi` visar högre effekt i ett spel, och kortet somnar fortfarande i vila

### B5b. Viloläge

- [ ] Vanligt viloläge: stäng locket, öppna det igen. Skärmen, wifi, ljud och NVIDIA-kortet (`prime-run glxinfo -B`) fungerar efteråt
- [ ] Valfritt viloläge till disk enligt [vila.md](vila.md): `cat /sys/power/resume` är inte `0:0`, och `systemctl hibernate` fortsätter där du var efter start
- [ ] Med `suspend-then-hibernate` och `HibernateDelaySec=2h`: datorn är avstängd två timmar efter att locket stängts, och fortsätter där du var

### B6. COSMIC

- [ ] `tools/cosmic/install-all.sh` går igenom
- [ ] `cosmic-greeter` visas efter start, och inloggningen fungerar
- [ ] Inloggningsskärmen har svensk layout redan första gången: inloggningen fungerar med ett lösenord som innehåller `@` eller `å` (byt tillfälligt med `passwd` om ditt inte gör det). Efter inloggningen visar COSMIC:s inställningar Svenska, och `ls ~/.config/cosmic/com.system76.CosmicComp/v1/xkb_config` finns inte förrän du ändrar något
- [ ] gnome-keyring låses upp vid inloggning
- [ ] polkit-dialogen visas via `cosmic-osd` (`pkexec true`)
- [ ] "Kör på diskret grafikkort" startar program på NVIDIA
- [ ] Panelens applets (nät, ljud, Bluetooth, batteri, ljusstyrka)
- [ ] Skärmlåset, och skärmen släcks efter inaktivitet
- [ ] Skärmdump, filhanteraren och inställningar
- [ ] Startprogrammet (`ai-launcher`, installerat av `install-all.sh`, se [agent.md](agent.md#startprogrammet)):
  - [ ] Super öppnar och stänger det, och knappen i panelen eller dockan gör det också
  - [ ] det går att skriva direkt efter Super, utan att de första bokstäverna försvinner
  - [ ] program startar, och `systemctl --user list-units 'app-*'` visar dem som egna enheter
  - [ ] `ljud` öppnar rätt sida i inställningarna, och en fil i `~/Dokument` öppnas i rätt program
  - [ ] `12,5*48`, Enter och Ctrl+V i ett annat program ger `600`
  - [ ] en fråga till agenten får svar i rutan. Ett verktyg som kräver godkännande visar knapparna, och Enter godkänner det inte
  - [ ] stäng rutan medan agenten arbetar: notisen kommer, och Super visar svaret
  - [ ] Alt+Tab med tre fönster, och ett snabbt tryck som byter till det förra
  - [ ] Tab på ett program: *Kör på det diskreta grafikkortet* startar det på NVIDIA
  - [ ] `lås` låser skärmen, `vila` söver datorn, och `stäng av` frågar först
  - [ ] två skärmar: det öppnas på den du arbetar på
  - [ ] det känns snabbt i skala 150–200 %, i ljust och mörkt läge
  - [ ] NVIDIA-kortet somnar som vanligt (`runtime_status` blir `suspended`)
- [ ] Panel-appleten "AI agent" finns i panelen från början, före notiserna, och fungerar som i A8
- [ ] `ai-health-notify` startar i COSMIC-sessionen (`systemctl --user status ai-health-notify.path`), och notiserna fungerar som i A9
- [ ] Systempanelen (`ai-monitor`, installerad av `install-all.sh`, se [agent.md](agent.md#systempanelen)):
  - [ ] syns i startprogrammet med ikon, också när du söker på "process" eller "minne", och COSMIC Monitor finns inte där
  - [ ] *Program* visar Firefox och COSMIC-programmen med sina riktiga namn och ikoner, och en rad per program
  - [ ] *Avsluta* stänger ett program du har startat
  - [ ] *Tjänster*: starta om `cups`. polkit-dialogen kommer upp, och tjänsten är igång efteråt. *Logg* visar rader
  - [ ] *Hälsa*: *Fråga agenten* öppnar terminalen med `ai` och frågan. *Kontrollera nu* ger en ny tid
  - [ ] *Värme och batteri* stämmer med `sensors` och COSMIC:s batteriapplet
  - [ ] *Program* med *Processer* rullar mjukt i helskärm, med hundratals rader (Programbutiken gjorde det inte först, se `style` i `agent/ai-store/src/app.rs`)
  - [ ] NVIDIA-kortet somnar med panelen öppen på *Översikt*: `runtime_status` blir `suspended`. Med *Grafik* öppen och inga program på kortet somnar det också, inom några minuter
  - [ ] `prime-run glxgears`: *Grafik* visar kortets belastning och `glxgears` bland programmen som håller det vaket
- [ ] Agentens logg (`ai-log`, installerad av `install-all.sh`, se [agent.md](agent.md#agentens-logg)):
  - [ ] syns i startprogrammet med ikon, även när du söker på "ångra"
  - [ ] be agenten ändra en rad i en fil den får ändra. Ändringen syns under *Ändringar* inom några sekunder, med rätt skillnad
  - [ ] *Ångra…* frågar efter ditt lösenord, filen är tillbaka och raden står som *Ångrad*. Avbryt i lösenordsrutan ger inget felmeddelande
  - [ ] ändra filen för hand efteråt: då står det *Ändrad sedan dess*, utan ångra-knapp
  - [ ] *Verktyg den använt* visar det agenten nyss gjorde
  - [ ] *Godkännanden* visas utan lösenord. Sätt *Starta om en tjänst* till *Tillåt alltid* och spara: agenten startar om `cups` utan att fråga. Sätt tillbaka
  - [ ] `sudo -u ai pkexec /usr/libexec/ai-log-admin approvals` nekas
- [ ] Loriner (`loriner`, installerad av `install-all.sh`, se [agent.md](agent.md#loriner)):
  - [ ] syns i startprogrammet med ikon och startar direkt
  - [ ] *Datorns egen AI*: systemagenten är ansluten. Fråga "vilka tjänster har fallerat?", och svara på en fråga om ett verktyg i fönstret
  - [ ] `sudo ai-local on`: den lokala modellen svarar, och kan läsa en fil i mappen
  - [ ] *Låt alla modeller titta på systemet*: en modell kan svara på vilka paket som är installerade
  - [ ] *Konton*: Claude, ChatGPT och Google installeras, webbläsaren öppnas, och kontot syns som inloggat efteråt
  - [ ] en API-nyckel sparas och modellerna listas
  - [ ] *Bläddra…* öppnar filväljaren via portalen
  - [ ] det känns snabbt i skala 150–200 % medan ett långt svar skrivs, och NVIDIA-kortet sover
  - [ ] *Agenter*: skapa en från en mall och ge den en uppgift. Den gör den, och en notis kommer i COSMIC. *Öppna* på notisen visar samtalet
  - [ ] en fråga om lov går att svara på direkt i notisen
  - [ ] samma sak med agentens modell satt till Claude, ChatGPT och Google: den kan spara i sitt minne
  - [ ] *Arbeta även när fönstret är stängt*: `systemctl --user status loriner-agents` är igång, en rutin går med fönstret stängt, och tjänsten är tillbaka efter omstart
  - [ ] *Ändringar* i ett git-projekt: en fil som agenten har ändrat syns, och en commit går att göra. En *Egen arbetskopia* går att ta hem
  - [ ] gå tillbaka till en tidigare fråga med filerna, och *Ångra*
  - [ ] *Webbsökning*: spara en nyckel och låt en modell söka
  - [ ] *Grupper*: skapa en från en mall och lägg till ett ärende. Det hamnar under *Att granska* när det är klart
  - [ ] *E-post*: Himalaya installeras med knappen, och Gmail ansluts med ett applösenord. En agent läser det senaste, skriver ett utkast som syns i Gmail, och visar hela brevet innan det skickas
  - [ ] byt språk till English under *Inställningar → Allmänt* och tillbaka
- [ ] Nätlabb (`natlabb`, installerad av `install-all.sh`, se [natlabb.md](natlabb.md)). Kräver kerneln med raderna för Nätlabb:
  - [ ] syns i startprogrammet med ikon, och fönstret är skarpt i skala 150–200 %
  - [ ] *Arkiv → Mallar* → en mall med VLAN, *Anslut* frågar efter ditt lösenord, *Bygg*: kablarna blir gröna och en ping mellan datorerna går fram
  - [ ] *AI*: systemagenten är förvald och ansluten. Be om två datorer och en switch: den ritar, frågar innan den bygger och testar med ping
  - [ ] samma sak med `sudo ai-local on` och den lokala modellen
  - [ ] *Arkiv → Mallar → Trådlöst nät* (kräver `iw`, `hostapd` och `wpa_supplicant`): datorn ansluter till labbets accesspunkt, och laptopens eget wifi och NetworkManager märker inget
  - [ ] *Nät → Feltest*: dra ur en kabel, avbrottet mäts och kabeln sätts tillbaka
  - [ ] *Riv* tar bort allt: `ip netns list` är tom, och wifi har fungerat hela tiden
  - [ ] *Kontroll av datorn* visar vad som saknas och hur du installerar det, utan att nämna `apt-get`
  - [ ] `sudo -u ai pkexec /usr/bin/natlabb helper` nekas
  - [ ] programmen för labben: `sudo lpkg install dnsmasq dhclient frr openvswitch tcpdump iperf3 hostapd ppp rp-pppoe`. Efter en omstart är `systemctl is-active ovsdb-server.socket ovs-vswitchd` `active` och `inactive`
  - [ ] mallarna *Trådlöst nät*, *PPPoE mot en leverantör* och en med OSPF: de byggs, och ping går fram. Laptopens eget wifi är anslutet hela tiden
  - [ ] en switch av typen Open vSwitch med VLAN: `systemctl is-active ovs-vswitchd` är nu `active`, och *Riv* tar bort bryggan (`sudo ovs-vsctl show` är tom)
  - [ ] fångst på en kabel, och *Mät hastighet* mellan två datorer
- [ ] Stowfold (installerad av `install-all.sh`, se [cosmic.md](cosmic.md#filhanteraren-och-terminalen)):
  - [ ] syns i startprogrammet och i dockan med ikon, och *Öppna mapp* i Firefox eller Kladd öppnar den. `xdg-mime query default inode/directory` svarar `io.github.felixarvid2.Stowfold.desktop`
  - [ ] F4 öppnar `ai-terminal` i mappen
  - [ ] Ctrl+J öppnar agenten, och överst står rätt leverantör. Med `sudo ai-local on` står det *Svarar på den här datorn*
  - [ ] *Föreslå en ordning i mappen* i en mapp med skräp ger ett kort med rader att kryssa ur. *Gör det*, sedan Ctrl+Z, och mappen är som förut
  - [ ] *Sammanfatta den här* med en markerad pdf svarar på innehållet, och *Hitta filmer större än 1 GB* öppnar en sökning
  - [ ] förslagen är begripliga även med den lokala modellen
  - [ ] *Tidigare versioner…* (Ctrl+Shift+H) på en textfil som du ändrat och sparat, efter `sudo systemctl start ai-home-snapshot` före ändringen: skillnaden stämmer, *Återställ* lägger tillbaka den, och Ctrl+Z ångrar
  - [ ] samma sak på en mapp där du tagit bort en fil: den står överst som *borttagen* och går att återställa
  - [ ] en annan användares filer syns inte, och `sudo -u ai python3 -c "import socket; s=socket.socket(socket.AF_UNIX); s.connect('/run/ai-history.sock'); print(s.recv(200))"` nekas
  - [ ] följer COSMIC:s tema och accentfärg när de ändras
  - [ ] kopiera och klistra in filer mellan Stowfold och COSMIC Files, och papperskorgen är gemensam
  - [ ] ett USB-minne syns, monteras med ett klick utan lösenord och matas ut. Ett krypterat frågar efter lösenordet
  - [ ] säkerhetskopiedisken monteras inte av sig själv
  - [ ] dra en fil till skrivbordet, till Firefox och till en mapp på en annan disk. Ctrl+Z ångrar
  - [ ] kopiera en stor fil på btrfs går på ett ögonblick (reflink)
  - [ ] det känns mjukt i skala 150–200 %, och NVIDIA-kortet somnar med Stowfold öppen (`runtime_status` blir `suspended`)
- [ ] Terminalen `ai-terminal` (installerad av `install-all.sh`):
  - [ ] Super+T öppnar den, och den är vald under *Standardprogram* i inställningarna
  - [ ] `ls /finns/inte` erbjuder *Förklara*, och agenten svarar i panelen. *Infoga* lägger förslaget på prompten utan att köra det
  - [ ] `nvim`, `htop` och `less` ser rätt ut, och Ctrl+Shift+C och Ctrl+Shift+V fungerar mot andra program
  - [ ] Ctrl+Shift+D delar fönstret, och det går att dra i kanten mellan rutorna
  - [ ] `sleep 11` med ett annat fönster över ger en notis när det är klart
  - [ ] *Kortkommandon* i menyn visar AMD-kortet nederst, och NVIDIA-kortet somnar med terminalen öppen (`runtime_status` blir `suspended`)
- [ ] Kladd (installerad av `install-all.sh`):
  - [ ] syns i startprogrammet med ikon
  - [ ] öppnar en `.md`, en `.docx` och en `.pdf` vid dubbelklick i filhanteraren (standardprogram via `/etc/xdg/mimeapps.list`)
  - [ ] en `.html` öppnas inte i Kladd
  - [ ] Ctrl+Skift+A visar anteckningarna, och en ny anteckning finns kvar efter omstart. Högerklick på Kladd i dockan har *Ny anteckning*
  - [ ] `kladd --ai-check` svarar att anslutningen till agenten fungerar
  - [ ] *Inställningar → AI-assistent* är av från början. När den är på visar Ctrl+Alt+I panelen, och agenten skriver ett kort brev och frågar innan den sparar det
  - [ ] `xdg-mime query default text/plain` svarar `kladd.desktop`
  - [ ] filväljaren går via portalen
  - [ ] ljud spelas i ett bildspel (ALSA via PipeWire)
  - [ ] stavningskontrollen finns för Svenska och English (US), och "dokumnet" stryks under med förslaget "dokument" (`hunspell-dicts`)
- [ ] Skrivbordsprogrammen (`lfs-programs`, installerade av `install-all.sh`, se [cosmic.md](cosmic.md#skrivbordsprogrammen)):
  - [ ] PrintScreen öppnar `ai-screenshot`. Bilden blir skarp med skärmens skala, och med en extra skärm inkopplad går det att välja på båda
  - [ ] *Hitta känsligt* och *Läs text* fungerar (`tesseract --list-langs` visar `eng` och `swe`)
  - [ ] Super+V öppnar urklippshistoriken, och `systemctl --user status ai-clipboard` är igång efter inloggningen
  - [ ] ett lösenord som kopieras ur din lösenordshanterare syns inte i historiken
  - [ ] en bild öppnas i `ai-viewer` och en `.flac` i `ai-music` vid dubbelklick. En film öppnas i COSMIC Player
  - [ ] ljudet går utan knäppar, och mediatangenterna styr `ai-music` och webbläsaren
  - [ ] `5 mil i km` och `20 usd` i startprogrammet ger svar, och Enter kopierar
  - [ ] startprogrammet lever kvar när du kopierar många gånger i rad (`journalctl --user -b | grep "not a valid new object id"` är tom)
- [ ] Bluetooth-hörlurar: parkoppla i COSMIC:s inställningar, ljud spelas, och mikrofonen fungerar i ett samtal (`wpctl status` visar dem)
- [ ] Emoji syns i färg i `ai-terminal` och i en webbläsare (`fc-match emoji` ger Noto Color Emoji)
- [ ] Ett USB-minne (FAT, exFAT eller NTFS) syns i COSMIC Files sidopanel, monteras med ett klick utan lösenord och kan matas ut. `gio mount -l` listar det
- [ ] Ett krypterat USB-minne (LUKS) frågar efter lösenordet och monteras
- [ ] Säkerhetskopiedisken (`ai-backup`) monteras inte av filhanteraren när den kopplas in
- [ ] `sftp://användare@dator/` i COSMIC Files adressfält öppnar en mapp på en annan dator, och Stowfold visar den sedan
- [ ] En Android-telefon med USB-läget "Filöverföring" syns i COSMIC Files, och en fil kan kopieras åt båda hållen (`libmtp`, gvfs med `mtp`). `mtp-detect` hittar den utan sudo
- [ ] Efter första inloggningen finns mapparna Hämtningar, Bilder, Dokument och de andra i hemkatalogen, och `xdg-open https://example.org` öppnar webbläsaren

### B7. Flatpak

Efter steg 12 i fas 6, se [flatpak.md](flatpak.md).

- [ ] `sudo lpkg install pyparsing libostree flatpak` går igenom, med BLFS:s GPGME 2
- [ ] `btrfs subvolume list /` visar `var/lib/flatpak`, och `flatpak remotes` visar `flathub` utan att du lagt till den
- [ ] `flatpak install flathub com.valvesoftware.Steam` som din användare (med i `wheel`) frågar inte efter lösenord
- [ ] `flatpak list --runtime` visar `org.freedesktop.Platform.GL.nvidia-620-85-02` och `GL32.nvidia-620-85-02`
- [ ] Steam syns i startprogrammet efter ny inloggning (`echo $XDG_DATA_DIRS` innehåller `/var/lib/flatpak/exports/share`)
- [ ] Steam och andra Flatpak-program har ikoner i startprogrammet. Saknas de läser gdk-pixbuf inga bilder: bygg om den efter glycin (fas 6 steg 4)
- [ ] Firefox som Flatpak (`flatpak install flathub org.mozilla.firefox`) spelar video med hårdvaruavkodning (`about:support`, avsnittet Media)
- [ ] LibreOffice som Flatpak som reserv för Kladd (ovanliga format som `.doc` och `.ppt`). Kladd letar bara efter `soffice` i `PATH` och under `/usr/lib/libreoffice`, så skapa ett omslag:
  ```bash
  flatpak install flathub org.libreoffice.LibreOffice
  printf '#!/bin/sh\nexec flatpak run --filesystem=/tmp --command=soffice org.libreoffice.LibreOffice "$@"\n' | sudo tee /usr/local/bin/soffice
  sudo chmod 755 /usr/local/bin/soffice
  ```
  Öppna en `.doc` i Kladd. Kladd lägger profilen och resultatet i en katalog under `/tmp`, och Flatpak-sandlådan har annars en egen `/tmp`, därav `--filesystem=/tmp` (Flatpak tillåter det, se `dont_export_in` i flatpak-exports.c). Själva dokumentet når LibreOffice ändå, eftersom Flatpaken har `--filesystem=host`. Fungerar det inte, skriv felet här.
- [ ] ett spel startar på NVIDIA med `prime-run %command%` (MangoHud eller `nvidia-smi` visar processen)
- [ ] Programbutiken (`ai-store`, installerad av `install-all.sh`, se [flatpak.md](flatpak.md#programbutiken)):
  - [ ] syns i startprogrammet med ikon, och COSMIC Store finns inte där
  - [ ] första starten hämtar katalogen och visar *Utforska* med bilder
  - [ ] installerar ett program utan lösenord (du är med i `wheel`), med förlopp. Därefter fungerar *Öppna* och *Avinstallera*
  - [ ] storleken på programmets sida stämmer ungefär med det som hämtas
  - [ ] *Avbryt* mitt i en installation: `flatpak list` visar inte programmet
  - [ ] *Uppdateringar* visar samma program som `flatpak remote-ls --updates`, och *Uppdatera allt* går igenom
  - [ ] *Appletar*: *Lägg till källan*, installera en applet, och lägg den på panelen i COSMIC:s inställningar
  - [ ] *Fråga agenten* öppnar terminalen med `ai` och frågan
  - [ ] rullning och bilder känns mjuka i skala 150–200 % på laptopens skärm, i ljust och mörkt läge
  - [ ] NVIDIA-kortet somnar med butiken öppen (`runtime_status` blir `suspended`)
  - [ ] en `.flatpakref` från webbläsaren öppnas i butiken, som frågar först
- [ ] be agenten "vilka flatpak-program har jag?": den använder `flatpak_apps`
- [ ] `systemctl start ai-flatpak-updates` går igenom (som `ai`, i sandlådan), och `cat /var/cache/ai-flatpak/updates.json` visar `"updates"`. Väntar en uppdatering syns den i `ai-health` som info
- [ ] hälsokollens varning efter en uppgradering av drivrutinen: byt till en annan `nvidia-*`-version, starta om och kör `ai-health check` före och efter `flatpak update`
- [ ] en ny snapshot av `/` (`sudo ai-snapshot create test`): `/.snapshots/<id>/snapshot/var/lib/flatpak` är en tom katalog, så programmen följer inte med
- [ ] Med `steam-devices`: en handkontroll (USB och Bluetooth) fungerar i Steam och syns under Inställningar → Handkontroll
- [ ] Dokumentskanner (`org.gnome.SimpleScan`) hittar skrivarens skanner på nätet och skannar en sida (kräver Avahi och mDNS-regeln i brandväggen)

### B8. USB-minnet ([installation.md](installation.md))

- [ ] `sudo tools/lfs-avbild.sh skapa ~/lfs.img` på Pop!_OS: `btrfs subvolume list /mnt/lfs` visar `@`, `@home`, `@snapshots`, `var/log` och `var/cache`, och `ls -ls ~/lfs.img` visar att filen är gles
- [ ] Efter en omstart av Pop!_OS monterar `montera` avbilden igen, och `avmontera` lämnar inget kvar i `findmnt | grep lfs`
- [ ] `sudo tools/lfs-avbild.sh usb ~/lfs.img /dev/sdX` frågar efter `JA` och vägrar Pop!_OS egen disk (`something on it is mounted`)
- [ ] F12 visar USB-minnet, och GRUB-posten "AI-native LFS (live)" startar utan initramfs: inget `VFS: Unable to mount root fs`
- [ ] `findmnt /` visar minnets `ai-live`-partition med `subvol=/@`, och `cat /etc/machine-id` är inte tom efter starten
- [ ] Inloggad som `live` utan att skriva något, i COSMIC efter fas 6 (`[initial_session]`), och `sudo -n true` fungerar. Efter utloggning går det att logga in igen med lösenordet `live`
- [ ] `systemctl status ai-firstboot` visar att den körde, och `/etc/ai/client/goose-secret` finns (efter fas 5)
- [ ] Installationsprogrammet startar av sig självt och finns i programmenyn. Sidan med diskar visar laptopens disk, och USB-minnet som "Går inte: the running system is on it"
- [ ] En fil i hemkatalogen finns kvar efter en omstart från minnet

### B9. Installationen

- [ ] Före: filerna från Pop!_OS är kopierade till en extern disk
- [ ] Användarsidan säger till om felaktiga namn och olika lösenord, och *Nästa* går inte att trycka på förrän allt stämmer
- [ ] *Radera och installera* går inte att trycka på innan kryssrutan är ikryssad
- [ ] Förloppet går igenom alla tio steg, och sidan *Klart* kommer. Tid: ____ minuter
- [ ] Efter omstart utan minnet: `efibootmgr` visar "AI-native LFS" först, GRUB startar, och inloggningsskärmen visar din användare
- [ ] `lsblk -o NAME,SIZE,FSTYPE,PARTLABEL` visar `EFI`, `lfs-swap` (16 GB) och `lfs`, och Pop!_OS partitioner är borta
- [ ] `id` visar grupperna wheel, ai-users, audio, video, input och render, och `sudo` fungerar med ditt lösenord. `sudo passwd -S root` visar `L` (låst)
- [ ] `getent passwd live` och `ls /etc/sudoers.d /etc/polkit-1/rules.d /etc/xdg/autostart` visar inget av live-minnet, och `/etc/greetd/cosmic-greeter.toml` har ingen `[initial_session]`
- [ ] `/etc/machine-id` skiljer sig från minnets, och `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` skiljer sig från minnets (om OpenSSH är byggt)
- [ ] `sudo ai-set-key` och `sudo systemctl enable --now ai-goose`, och appleten svarar
- [ ] Wifi som du anslöt till på minnet fungerar direkt
- [ ] B1–B7 igen på den installerade disken, särskilt viloläge till disk (`resume=` på kernelraden)
- [ ] Med Nix installerat före avbilden: `sudo btrfs subvolume list /` visar `nix` också på den installerade disken, och `nix profile list` fungerar

### B10. distrobox och Nix ([containrar.md](containrar.md))

Efter steg 13 i fas 6. Provat i en container, men inte på riktig hårdvara.

- [ ] `sudo lpkg install go conmon crun passt catatonit netavark podman distrobox nix` går igenom. Tid för go och podman: ____ minuter
- [ ] `cat /etc/subuid /etc/subgid` har en rad för din användare (`din:100000:65536`)
- [ ] Efter ny inloggning: `sudo btrfs subvolume list / | grep -E 'containers|nix'` visar `nix` och `home/<du>/.local/share/containers`. Kontrollera med `stat -c %i ~/.local/share/containers` (256 betyder subvolym)
- [ ] `podman info` visar `cgroupVersion: v2`, `ociRuntime` crun, `rootless: true` och `graphDriverName: overlay`, utan fel
- [ ] `podman run --rm docker.io/library/alpine echo hej` som din användare, och `sudo podman run --rm docker.io/library/alpine echo hej` (kräver kerneln med NAT-modulerna; ett nft-fel betyder att de saknas)
- [ ] `podman run --rm docker.io/library/alpine wget -qO- https://example.com` får svar (pasta), och brandväggen stoppar det inte
- [ ] `distrobox create --name ubuntu --image docker.io/library/ubuntu:24.04` och `distrobox enter ubuntu`: `whoami` och `ls ~` är som utanför, och `sudo apt update && sudo apt install -y htop` fungerar
- [ ] Ett grafiskt program i lådan (`sudo apt install -y gnome-calculator` och sedan `gnome-calculator`) öppnas i COSMIC via Wayland, och `distrobox-export --app gnome-calculator` lägger det i startprogrammet
- [ ] Ljud från lådan (`sudo apt install -y pulseaudio-utils`, `paplay /usr/share/sounds/alsa/Front_Center.wav` om filen finns)
- [ ] `distrobox create --nvidia --name cuda --image docker.io/library/ubuntu:24.04` och i lådan `nvidia-smi` visar RTX 5060
- [ ] `distrobox rm ubuntu cuda` tar bort lådorna, och `podman system df` visar vad som är kvar
- [ ] En snapshot av `/home` och `du -sh` på den visar att avbilderna inte ingår
- [ ] Nix: `systemctl status nix-daemon.socket` är aktiv, och `nix --version` ger 2.36.1 i ett nytt skal
- [ ] `nix shell nixpkgs#cowsay -c cowsay hej` (laddar ner nixpkgs första gången) och `nix profile add nixpkgs#ripgrep`. Då ger `which rg` `~/.nix-profile/bin/rg`
- [ ] `ps -o user,cmd -C nix-daemon` och under ett bygge (`nix build nixpkgs#hello --rebuild`) syns `nixbld`-användare, inte root eller du
- [ ] `sudo ai-snapshot create test` följt av `ls /.snapshots/<id>/snapshot/nix` visar en tom katalog
- [ ] `nix-collect-garbage -d` frigör plats, och `ripgrep` finns kvar
