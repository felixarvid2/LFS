# AI-agenten: installation och konfiguration

## Komponenter

| Del | Fil | Vad den gör |
|---|---|---|
| Harness | `goose serve` (`recipes/goose`) | Agent-loopen, kontakten med leverantören och ACP-servern på `127.0.0.1:3284` |
| Starter | `ai-goose-start` (`agent/src/ai_agent/goose_launcher.py`) | Läser `/etc/ai/agent.toml` och hemligheterna och startar `goose serve` |
| Tjänst | `ai-goose.service` | Kör som användaren `ai` i en hårt låst systemd-sandlåda |
| Verktyg | `ai-mcp-systemd` (`agent/src/ai_agent/mcp_systemd.py`) | Läser units, status, journal och boot-tider. Ändrar ingenting |
| Verktyg | `ai-mcp-packages` (`agent/src/ai_agent/mcp_packages.py`) | Läser lpkg:s paketdatabas och recepten. Ändrar ingenting |
| Verktyg | `ai-mcp-network` (`agent/src/ai_agent/mcp_network.py`) | Läser NetworkManagers status, enheter, anslutningar och wifi. Ändrar ingenting |
| Verktyg | `ai-mcp-hardware` (`agent/src/ai_agent/mcp_hardware.py`) | Läser hårdvaran ur `/sys` och `/proc`. Ändrar ingenting |
| Verktyg | `ai-mcp-snapshot` (`agent/src/ai_agent/mcp_snapshot.py`) | Listar och jämför snapshots, och skapar nya via `ai-snapshotd` |
| Verktyg | `ai-mcp-actions` (`agent/src/ai_agent/mcp_actions.py`) | Det agenten får ändra: starta om tjänster, ansluta och koppla från sparade nätverk, byta energiprofil. polkit avgör |
| Verktyg | `ai-mcp-changes` (`agent/src/ai_agent/mcp_changes.py`) | Ändrar konfigurationsfiler i `/etc` och installerar paket med lpkg, via `ai-changesd` |
| Ändringshjälpare | `ai-changesd` (`changesd.py`), `ai-changes.socket` | Root-process som startas per anrop. Frågar polkit, tar en snapshot och skriver filen eller startar installationen |
| Ändringsloggen | `ai-changes` (`changes.py`), `/var/lib/ai-changes` | Varje ändring agenten gjort, med diff, och ångra |
| Snapshot-hjälpare | `ai-snapshotd` (`snapshotd.py`), `ai-snapshot.socket` | Root-process som startas per anrop. Kan bara skapa snapshots, och frågar polkit först |
| Snapshots för dig | `ai-snapshot` (`snapshot_cli.py`) | Lista, jämföra, skapa, ta bort och rulla tillbaka |
| Hälsokollen | `ai-health` (`health.py`), `ai-health.timer`, `ai-health-notify` | Letar efter problem varje timme utan att fråga modellen och säger till med en notis |
| Säkerhetsmeddelanden | `ai-advisories` (`advisories.py`), `ai-advisories.timer` | Hämtar LFS/BLFS:s säkerhetsmeddelanden varje dag och jämför dem med de installerade paketen |
| Säkerhetskopior | `ai-backup` (`backup.py`), `ai-home-snapshot.timer`, `ai-backup.service` | Snapshots av `/home` varje timme, och kopior av `/` och `/home` till en extern disk |
| Diskhälsa | `ai-disk-health` (`disks.py`), `ai-disk-health.timer` | Läser diskarnas SMART-värden en gång om dagen som root, så att hälsokollen varnar innan SSD:n går sönder |
| BIOS-bevakning | `ai-firmware` (`firmware.py`), `ai-firmware.timer` | Läser Lenovos katalog för maskintypen en gång i veckan och säger till när det finns en nyare BIOS, med Lenovos ändringslista och CVE-nummer |
| Batteriet | `ai-battery-charge` (`battery.py`), `/etc/battery-charge.conf`, `battery-charge.service` | Laddgränsen: Lenovos sparläge (laddar till ungefär 80 %) eller en gräns i procent |
| Omstarter | `ai-restarts` (`restarts.py`), `ai-restarts.service` | Hittar tjänster och sessioner som fortfarande kör filer som en uppdatering har ersatt |
| Lokal modell | `ai-local` (`local.py`), `ai-llm.service`, `llama-server` (`recipes/llama-cpp`) | Reserven när nätet ligger nere: en modell på RTX 5060 som agenten byter till med `sudo ai-local on` |
| Stående godkännanden | `ai-approvals` (`approvals.py`) | Vilka verktyg goose kör utan att fråga, eller aldrig kör |
| Maskering | `agent/src/ai_agent/redact.py` | Ersätter lösenord, wifi-nycklar, tokens och privata nycklar med `[REDACTED]` innan något skickas till modellen |
| Konfiguration | `/etc/ai/agent.toml` | Leverantör, modell, goose-läge och sekretessregler |
| Klient | `ai` (`agent/src/ai_agent/cli.py`) | Frågar agenten från en terminal via ACP och frågar dig innan verktyg körs |
| Startprogrammet | `ai-launcher` (`agent/ai-launcher`, Rust och libcosmic) | Super och Alt+Tab: program, fönster, inställningar, filer och agenten i en sökning, i stället för COSMIC Launcher. Se [Startprogrammet](#startprogrammet) |
| Plugin för Pop!_OS | `ai-launcher-plugin` och `/usr/lib/pop-launcher/plugins/ai/plugin.ron` | `ai <fråga>` i COSMIC Launcher öppnar frågan i en terminal med `ai`. Behövs bara där COSMIC Launcher finns kvar |
| Panel-applet | `cosmic-applet-ai` (`agent/cosmic-applet-ai`, Rust och libcosmic) | Samtal med agenten och knappar för godkännanden i COSMIC-panelen, via ACP |
| Terminalen | `ai-terminal` ([eget repo](https://github.com/felixarvid2/terminal), Rust och wgpu) | Förklarar kommandon som misslyckas och föreslår nya, via ACP. Se [Terminalen](#terminalen) |
| Filhanteraren | `stowfold` ([eget repo](https://github.com/felixarvid2/Linux-file-manager), Rust och libcosmic) | Svarar på frågor om filerna du ser och föreslår ändringar som du godkänner, via ACP. Se [Filhanteraren](#filhanteraren) |
| Systempanelen | `ai-monitor` (`agent/ai-monitor`, Rust och libcosmic) | Hälsokollens fynd, program, tjänster och resurser i ett fönster, i stället för COSMIC Monitor |
| Agentens logg | `ai-log` (`agent/ai-log`, Rust och libcosmic), med `ai-log-admin` för det som kräver root | Allt agenten har ändrat, med ångra, vilka verktyg den använt och vad den får göra utan att fråga. Se [Agentens logg](#agentens-logg) |
| Tidigare versioner | `ai-historyd` (`agent/src/ai_agent/history.py`), `ai-history.socket` | Ger filhanteraren dina egna filer ur ögonblicksbilderna av `/home`. Se [Tidigare versioner](#tidigare-versioner-av-dina-filer) |
| Loriner | `loriner` (`recipes/loriner`, [eget repo](https://github.com/felixarvid2/rust-harness), Rust och libcosmic) | Ett fönster för att låta en AI-modell arbeta i en mapp. Använder systemagenten och den lokala modellen, och Claude, ChatGPT, Google och API-nycklar. Har också självständiga agenter. Se [Loriner](#loriner) |
| Nätlabb | `natlabb` (`recipes/natlabb`, [eget repo](https://github.com/felixarvid2/natlabb), Rust och egui) | Ritar, bygger och felsöker virtuella nät åt dig, via ACP och med egna verktyg för samtalet. Se [natlabb.md](natlabb.md#agenten) |
| Kladd | `kladd` (`recipes/kladd`, [eget repo](https://github.com/felixarvid2/kladd-text-editor), Rust och egui) | Läser, skriver, formaterar och sparar i texteditorn åt dig, via ACP och med egna verktyg för samtalet. Av tills du slår på den i *Inställningar → AI-assistent*. Se [Kladds handbok](https://github.com/felixarvid2/kladd-text-editor/blob/main/docs/handbok.md#ai-assistent) |
| Programbutiken | `ai-store` (`agent/ai-store`, Rust och libcosmic) | Program från Flathub, i stället för COSMIC Store. *Fråga agenten* om ett program innan du installerar det. Se [flatpak.md](flatpak.md#programbutiken) |

## Installation

Förutsättningar:
- LFS-systemet med make-ca, så att HTTPS fungerar
- systemd och Python 3
- goose installerat med `lpkg install goose`

```bash
sudo /usr/src/ai-native-lfs/system/install-agent.sh
sudoedit /etc/ai/agent.toml          # välj leverantör och modell
sudo ai-set-key                      # API-nyckeln krypteras med systemd-creds
sudo systemctl enable --now ai-goose
journalctl -u ai-goose -f
```

Skriptet `install-agent.sh` gör följande:
- skapar användaren `ai`
- installerar `ai-agent` i `/opt/ai/venv`
- lägger konfigurationen i `/etc/ai/` och goose-konfigurationen i `/var/lib/ai/.config/goose/`
- skapar ACP-hemligheten (`goose-secret`) med `/usr/libexec/ai-firstboot`, och slår på `ai-firstboot.service`. I bygget i chroot (systemd körs inte, [installation.md](installation.md)) slås enheterna på utan att startas, och hemligheten skapas vid första starten. `ai-install` tar bort den ur kopian, så varje maskin får en egen
- installerar enheterna, däribland hälsokollens timer och notiser
- slår bara på timrarna för snapshots av `/home` och säkerhetskopior om `ai-snapshot check` godtar btrfs-layouten. Utan den (till exempel Pop!_OS på ext4) stängs de av, även om de var på. Kör skriptet igen när layouten finns

**Avinstallera:** `sudo system/uninstall-agent.sh` stänger av och tar bort program, enheter och polkit-regler. Inställningarna i `/etc/ai` (med API-nyckeln), ändringsloggen, agentens tillstånd, den lokala modellen och användarna `ai`, `ai-llm` och gruppen `ai-users` blir kvar, så att `install-agent.sh` kan fortsätta där den slutade. Med `--purge` försvinner också de. Skriptet visar först agentens ändringar i `/etc`, eftersom `ai-changes undo` inte finns kvar efteråt. Snapshots, säkerhetskopior, `/etc/battery-charge.conf` och paket från lpkg rörs aldrig.

## Fråga agenten: `ai` och startprogrammet

Lägg först till din vanliga användare i gruppen `ai-users` och logga ut och in:

```bash
sudo usermod -aG ai-users $USER
```

```bash
ai varför startar inte bluetooth?     # en fråga, sedan avslut
ai                                    # samtal, avsluta med Ctrl-D
ai -i varför går fläkten hela tiden?  # fråga och fortsätt samtalet
```

- Svaret visas medan det skrivs. Verktygsanrop visas som `⚙ systemd: failed units`.
- **Godkännande:** när goose vill köra ett verktyg som kräver godkännande visar `ai` verktyget och dess argument och frågar `Allow? [y] once, [a] always, [N] no`.
  - `y` tillåter bara den gången.
  - `a` ger ett **stående godkännande**: verktyget körs utan fråga från och med nu, också efter omstart. Se [Stående godkännanden](#stående-godkännanden).
  - Allt annat nekar.
  - **Notis med knappar:** samma fråga visas också som en skrivbordsnotis med knapparna *Allow once*, *Always allow* och *Deny*. Det första svaret gäller, i notisen eller i terminalen, och den andra frågan stängs. Notisen kräver `notify-send` (libnotify), en grafisk session och en notisserver som visar knappar, som COSMIC:s. `AI_NOTIFY=0` stänger av den.
  - Finns varken terminal eller notis nekas alla anrop som skulle ha frågat. Det gäller till exempel när stdin är en pipe och ingen grafisk session finns.
- **Ctrl-C** avbryter svaret som pågår. I väntan på en ny fråga avslutar det `ai`.
- **Startprogrammet:** tryck Super, skriv frågan och tryck Enter. Svaret kommer i samma ruta, se [Startprogrammet](#startprogrammet).
- **COSMIC Launcher** (på Pop!_OS): skriv `ai <fråga>` och tryck Enter. Frågan öppnas i en terminal med `ai -i`, så att du kan godkänna verktyg och fortsätta samtalet där. Pluginet kontaktar inte agenten medan du skriver, och det har aldrig hemligheten. Terminalen är `ai-terminal`, annars `cosmic-term`, eller det du anger i `AI_TERMINAL` (till exempel `foot`).
- Klienten säger i `initialize` att den varken ger agenten filåtkomst eller terminal (`fs`, `terminal`). Agenten når bara datorn genom sina MCP-servrar.

### Stående godkännanden

Ett stående godkännande gäller ett verktyg, till exempel att agenten alltid får starta om tjänster. Det ändrar bara om goose frågar dig. Vad verktyget får göra bestäms fortfarande av polkit och MCP-servern. Du ställer in dem i [Agentens logg](#agentens-logg) eller med kommandot nedan. Valen sparas i gooses egen fil `/var/lib/ai/.config/goose/permission.yaml` och gäller i både `approve` och `smart_approve`.

```bash
sudo ai-approvals                          # alla verktyg: läser eller ändrar, och om goose frågar
sudo ai-approvals allow restart_service    # körs utan fråga
sudo ai-approvals never connect_network    # nekas utan fråga
sudo ai-approvals ask restart_service      # tillbaka till att fråga varje gång
sudo ai-approvals reset                    # ta bort alla stående val
```

- **Verktygsnamn:** skriv namnet som `ai` visar det (`actions: restart service`), med servern (`actions__restart_service`) eller bara verktyget (`restart_service`).
- **Omstart:** en ändring startar om `ai-goose.service`, eftersom goose bara läser filen när den startar. Ett pågående samtal avslutas då. Med `--no-restart` gäller ändringen från nästa start.
- **`a` i `ai`:** svarar du `a` sparar goose valet i samma fil, och utan omstart.

**Tänk på** att ett stående godkännande också gäller när agenten har lurats av text den läst, till exempel en loggrad med instruktioner. Ge det därför bara för verktyg vars värsta utfall du kan leva med. För `actions` begränsar polkit-regeln redan vad som kan hända: en omstart av en tillåten tjänst, ett byte mellan sparade nätverk eller ett byte av energiprofil.

**Hemligheten.** `goose serve` kräver ACP-hemligheten i varje anslutning (huvudet `X-Secret-Key`, annars HTTP 401). `ai-firstboot` dekrypterar den och lägger en kopia i `/etc/ai/client/goose-secret`, läsbar bara för root och gruppen `ai-users`. Kopian är okrypterad och skyddas bara av filrättigheterna. `AI_ACP_SECRET` i miljön går före filen.

## Appleten i COSMIC-panelen

![Appleten med två fynd från hälsokollen, ett samtal och en fråga om godkännande](bilder/cosmic-applet-ai.png)

*Demobygge (`--features demo`) i en weston-kompositor utan skärm, alltså inte på laptopen. I panelen flyttar COSMIC in popupen på skärmen.*

`cosmic-applet-ai` är en egen ikon i panelen. Den byggs med lpkg (`recipes/cosmic-applet-ai`) och installeras av `tools/cosmic/install-all.sh`. Receptet för `cosmic-panel` lägger den i standardpanelen, före notiserna. Har du redan ändrat din panel lägger du till den själv under *Inställningar → Skrivbord → Panel → Applets* ("AI agent").

- **Ikonen** visar läget:
  - pratbubbla: redo
  - snurrande pilar: agenten arbetar
  - frågetecken: agenten väntar på ditt godkännande
  - varningstriangel: redo, men [hälsokollen](#hälsokollen) har hittat något
  - utloggad användare: ingen kontakt med `goose serve`
- **Hälsokollen:** överst i popupen visas upp till tre problem och varningar från [hälsokollen](#hälsokollen). *Ask* bredvid ett fynd skickar frågan om det till agenten. Appleten läser rapporten en gång i minuten.
- **Popupen** visar samtalet: dina frågor, agentens svar medan det skrivs och verktygsanropen. Ett misslyckat anrop får en varningsikon.
- **Fältet längst ned** skickar en fråga med Enter eller *Send*. Medan agenten svarar blir knappen *Stop*, som avbryter svaret.
- **Ny konversation** (ikonen uppe till höger) stänger sessionen och öppnar en ny.
- **Godkännande:** när goose vill köra ett verktyg som kräver godkännande visas verktyget och argumenten i ett kort med *Allow once*, *Always allow* och *Deny*.
  - *Always allow* ger ett stående godkännande, precis som `a` i `ai`. Appleten visar kommandot som ångrar det (`sudo ai-approvals ask …`).
  - Är popupen stängd när frågan kommer blir ikonen ett frågetecken, och en notis säger att agenten väntar. Svaret ges i popupen.
  - Ett obesvarat kort nekas om goose hinner fråga om något annat, eller om du startar en ny konversation.
- **Anslutningen:**
  - Adressen läses ur `[goose]` i `/etc/ai/agent.toml` och hemligheten ur `/etc/ai/client/goose-secret`, som för `ai`. Du måste alltså vara med i `ai-users`.
  - Om goose startas om ansluter appleten igen efter 1–30 sekunder, med en ny session. Samtalet finns kvar i popupen, men agenten minns det inte.
  - Precis som `ai` ger appleten agenten varken filåtkomst eller terminal.
- **Felsökning:**
  - `cosmic-applet-ai --check` ansluter och öppnar en session utan panel.
  - `cosmic-applet-ai --check "fråga"` skriver också ut svaret. Godkännanden nekas alltid i det läget.
  - Loggning: `RUST_LOG=debug`.
- Appleten är en separat ACP-klient. Den ser bara sina egna sessioner, inte samtal i `ai`.

## Startprogrammet

![Till vänster en sökning på "rapport": filer, ett program och agenten i samma lista. Till höger ett svar från agenten som ber om godkännande](bilder/ai-launcher.png)

`ai-launcher` öppnas med Super och söker på ett ställe. Det ersätter COSMIC Launcher och byggs av `tools/cosmic/install-all.sh`.

| Skriv | Få |
|---|---|
| inget | programmen du använder mest, öppna fönster, ett pågående samtal med agenten och senaste filerna |
| `fire`, `lw` | program, på namn, initialer (LibreOffice Writer), nyckelord eller med ett stavfel (`fierfox`) |
| `ljud`, `skärm` | sidan i COSMIC:s inställningar |
| `rapport höst` | filer och mappar i hemkatalogen, på namnet. Orden får stå i vilken ordning som helst |
| `12,5*48`, `15% av 320`, `sqrt(2)` | svaret. Enter kopierar det |
| `stäng av`, `lås`, `vila` | datorn. Starta om, stäng av och logga ut frågar först |
| `lwn.net` | webbsidan |
| `t:htop` | kommandot i en terminal |
| `varför går fläkten?` | agenten. En fråga hamnar överst av sig själv, och `ai <något>` går alltid till agenten |

**Tangenter:** pilarna väljer, Enter öppnar och Ctrl+1–9 öppnar en rad direkt. Tab (eller högerklick) visar vad mer som går att göra: programmets egna åtgärder, köra på det andra grafikkortet, öppna mappen en fil ligger i, stänga ett fönster. Esc rensar och stänger sedan.

**Agenten** svarar i samma ruta, och du kan fråga vidare där.

- När agenten vill köra ett verktyg som kräver godkännande visas verktyget och argumenten med *Tillåt en gång* (Ctrl+Y), *Tillåt alltid* och *Neka* (Ctrl+D). Enter svarar aldrig på den frågan, så att ett tryck för mycket inte godkänner något. *Tillåt alltid* är ett [stående godkännande](#stående-godkännanden).
- Du kan stänga rutan medan agenten arbetar. En notis säger till när svaret eller en fråga om godkännande har kommit. Samtalet finns kvar i 30 minuter.
- Inget skickas till agenten medan du skriver, bara när du väljer *Fråga agenten*. Sökningen på webben (DuckDuckGo) öppnas också först när du väljer den.
- Anslutningen till goose är samma kod som i panel-appleten, och kräver att du är med i `ai-users`.

**Alt+Tab** visar fönstren med det senast använda först. Ett snabbt tryck byter direkt mellan de två senaste.

**Så passar det in i COSMIC:** sessionen, kortkommandona och panelknappen startar `cosmic-launcher` och `com.system76.CosmicLauncher.desktop`. Paketet installerar båda namnen, så inget annat behöver ändras. Därför kan det inte ligga bredvid paketet `cosmic-launcher`. För att gå tillbaka: `lpkg remove ai-launcher` och `lpkg install pop-launcher cosmic-launcher`.

**Filerna** läses in som en lista med namn i minnet, inte innehållet, och inget sparas på disk. Listan läses om när du öppnar rutan och den är äldre än två minuter. Dolda filer, cachar, `node_modules` och nätverksdiskar är inte med, och högst 400 000 namn. Hur ofta du startar program sparas i `~/.local/state/ai-launcher/usage.json`.

**Räkna:** vanliga tal räknar startprogrammet själv. Enheter, valutor och annat (`5 mil i km`, `20 usd`, `1299 kr - 30 %`) frågar det miniräknaren `ai-calc` om, när den är installerad (se [cosmic.md](cosmic.md#skrivbordsprogrammen)). Dagens första fråga om en valuta hämtar kurserna från Europeiska centralbanken.

**Finns i COSMIC Launcher men inte här:** egna plugin och skript för pop-launcher, och sökning med `find` utanför hemkatalogen.

## Terminalen

I `ai-terminal` förklarar agenten fel och föreslår kommandon. Hur den används i stället för COSMIC Terminal står i [cosmic.md](cosmic.md#filhanteraren-och-terminalen).

- **Förklara** visas när ett kommando misslyckas (eller Ctrl+Shift+E). Agenten får kommandot, felkoden och utskriften, och svarar i en panel i fönstret. Ctrl+Shift+A öppnar panelen för egna frågor.
- **Infoga** lägger ett föreslaget kommando på prompten. Det körs först när du trycker Enter.
- **Inget skickas förrän du ber om det.** Lösenord och nycklar som matchar reglerna i `[privacy]` i `agent.toml` stryks först, och *Visa det som skickades* visar vad agenten fick.
- **Verktyg** godkänns i panelen, som i startprogrammet.

`ai-terminal --check "hej"` provar förbindelsen med agenten.

## Filhanteraren

I Stowfold öppnar Ctrl+J en panel där du frågar agenten om filerna du ser: *Föreslå en ordning i mappen*, *Sammanfatta den här*, *Döp om efter innehållet*. Panelen finns bara när `/etc/ai/agent.toml` finns.

goose kan inte läsa hemkatalogen (`ProtectHome=yes`), och så är det fortfarande. Stowfold skickar med det som behövs i själva frågan och lämnar inte ut några filer eller någon terminal till goose.

- **Det här skickas:** namn, typ, storlek, datum och etiketter på det som syns (högst 300) och texten i filer du har markerat (högst 12, tillsammans högst 24 000 tecken). Det står under fältet, går att klicka bort, och skickas först när du frågar. Vid varje fråga står vad som gick iväg.
- **Det här skickas inte:** det som `[privacy]` i `agent.toml` tar bort. Lösenord och nycklar stryks med samma regler som i `redact.py`, och det som ligger under `never_read` nämns inte ens. Där kan du lägga till egna mappar, till exempel `"/home/*/Dokument/Privat"`. Stowfold förstår också `"~/Dokument/Privat"`, men agentens egna verktyg gör det inte. Kan en regel inte tolkas skickas ingenting.
- **Förslag** kommer som ett kort med en rad per steg: flytta, byta namn, ny mapp, etikett eller papperskorgen. Du kryssar ur det du inte vill ha och trycker *Gör det*. Ctrl+Z ångrar allt på en gång.
- **Stowfold litar inte på förslaget.** Det får bara röra filer som agenten har fått se. Målen måste ligga i mappen eller i hemkatalogen och får inte vara dolda, inte heller genom en länk. Inget skrivs över och inget raderas. Det som inte går för sig utelämnas, och kortet säger varför.
- **Sökningar och markeringar** görs direkt, eftersom de inte ändrar något.
- **Verktyg** kan bara tillåtas en gång här. Texten i en fil kan innehålla instruktioner till agenten, så *alltid* finns inte. Ett [stående godkännande](#stående-godkännanden) som du har gett någon annanstans gäller även frågor från Stowfold.

## Systempanelen

![Översikten: två fynd från hälsokollen och kort för processor, minne, grafik, disk, nätverk och batteri](bilder/ai-monitor.png)

*Demobygge i en weston-kompositor utan skärm. Hälsofynden, grafiken, diskens hastighet, nätverket, temperaturen och batteriet är påhittade, och resten är containerns. Alltså inte laptopen.*

`ai-monitor` är ett eget program i menyn (*Systempanel*, eller *System Panel* på engelska) och ersätter COSMIC Monitor. Det byggs med lpkg (`recipes/ai-monitor`) och installeras av `tools/cosmic/install-all.sh`.

| Sida | Visar |
|---|---|
| Översikt | Hälsokollens läge och ett kort per resurs. Ett klick på kortet öppnar sidan |
| Hälsa | Alla fynd i `/var/lib/ai-health/report.json`, allvarligast först, med *Fråga agenten*. *Kontrollera nu* startar `ai-health.service` |
| Program | Allt som körs, ett program per rad: en webbläsare med fyrtio processer är en rad med summan. *Processer* visar dem en och en. Sök, sortera, *Avsluta* och *Tvinga* |
| Tjänster | systemds tjänster, de trasiga först: starta, stoppa, starta om och läs loggen. Både systemets och dina egna |
| Processor, Minne, Grafik, Disk, Nätverk | De senaste två minuterna, och fakta. Håll pekaren över kurvan för ett värde |
| Värme och batteri | Batteriets laddning, slitage och effekt, temperaturer och fläktar |

- **Fråga agenten** öppnar en terminal med `ai -i` och frågan, som hälsokollens notiser. Terminalen väljs på samma sätt som i startprogrammet (`AI_TERMINAL`). Frågan om ett program har med namnet, processorn och minnet, men aldrig kommandoraden, eftersom den kan innehålla lösenord.
- **Rättigheter:** panelen kör som du och har inga egna rättigheter. Du kan bara avsluta dina egna program. Ändringar av systemets tjänster går genom `systemctl`, och polkit frågar efter lösenordet. Panelen frågar alltid innan den avslutar, stoppar eller startar om något, och varnar när det skulle logga ut dig.
- **NVIDIA-kortet får sova:** ett kort som vilar mäts aldrig, och panelen ritas av processorn. Ett vaket kort frågas (med `nvidia-smi`) bara när sidan *Grafik* är öppen, och bara var 30:e sekund när det är sysslolöst. Sidan visar också vilka av dina program som håller kortet vaket.
- **Grafikläget** byter du överst på sidan *Grafik*: Hybrid, Bara AMD eller NVIDIA. Panelen frågar först, polkit frågar efter lösenordet, och läget gäller efter en omstart. Valet syns när paketet `gpu-mode` är installerat och datorn har ett NVIDIA-kort. Se [Grafiklägen](nvidia-hybrid.md#grafiklägen).
- **En viss sida** öppnas med till exempel `ai-monitor health` eller `ai-monitor gpu`. Ctrl+F går till sökfältet.
- **Finns i COSMIC Monitor men inte här:** grafikkortets användning per process, och kolumnen med processens prioritet.

## Agentens logg

![Ändringar: en inställningsfil med raderna som är borta och nya, och knappen Ångra](bilder/ai-log.png)

`ai-log` är ett eget program i menyn (*Agentens logg*, eller *Agent Log* på engelska). Det byggs med lpkg (`recipes/ai-log`) och installeras av `install-all.sh`. Det har tre sidor:

- **Ändringar** (`ai-log changes`): varje fil i `/etc` som agenten har ändrat via [`changes`](#mcp-servern-changes), med skäl, tid och vad som skiljer. *Ångra…* lägger tillbaka filen, och även det går att ångra. Har filen ändrats igen sedan dess säger programmet det i stället. Ett program som läser filen kan behöva startas om. Installerade paket ångras inte här, utan med [ögonblicksbilden](#snapshots) som togs innan.
- **Verktyg den använt** (`ai-log calls`): vad agenten har bett sina verktyg om den senaste månaden, ur systemets logg. Där syns att den frågade, inte om det gick bra. Du behöver vara med i gruppen `wheel`, `adm` eller `systemd-journal` för att läsa loggen.
- **Godkännanden** (`ai-log approvals`): [stående godkännanden](#stående-godkännanden) för varje verktyg: *Fråga*, *Tillåt alltid* eller *Aldrig*. Du gör alla val först och sparar dem tillsammans. Då startar goose om, och ett svar som pågår avbryts.

Programmet körs som du. Det som kräver root går genom `/usr/libexec/ai-log-admin`, som startas med `pkexec`. Varje åtgärd har en egen regel i `lfs.ainative.log.policy`:

| Åtgärd | Lösenord |
|---|---|
| Se godkännandena | nej, vid datorn |
| Ångra en ändring, eller se skillnaden i en fil som inte alla får läsa | ja, sedan inte igen på några minuter |
| Ändra godkännanden | ja, varje gång |

Agenten kan inte använda något av det: användaren `ai` nekas av `99-ai-deny.rules`, och regeln gäller bara den som sitter vid datorn.

## Loriner

`loriner` är ett eget program i menyn: du väljer en mapp och en modell, och modellen läser, skriver och kör kommandon där och frågar innan något ändras. Källkoden finns i [rust-harness](https://github.com/felixarvid2/rust-harness). Receptet är låst till en commit; för att uppgradera ändrar du version och commit i `recipes/loriner/recipe.toml`.

Loriner är till för dina egna projekt, och systemagenten för datorn. De möts på tre ställen, under *Inställningar → Datorns egen AI*:

| Val | Vad som händer | Kräver |
|---|---|---|
| Systemagenten | Samtalet går till `goose serve` över ACP, som i panel-appleten. Agenten kör som `ai`, i `/var/lib/ai`, med sina MCP-servrar och samma polkit-regler | att du är med i `ai-users` |
| Den lokala modellen | Loriner talar direkt med `llama-server` på porten i `[local]` och kör verktygen själv, som du | `sudo ai-local on` |
| Låt alla modeller titta på systemet | Startar MCP-servrarna `systemd`, `packages`, `network` och `hardware` som du, bara för att läsa | att `install-agent.sh` har körts |

- **Rättigheter:** Loriner kör som du, inte som `ai`. Med en egen modell gäller därför *inte* agentens säkerhetsmodell: kommandon körs som du, utan sandlåda, och skyddet är frågan i fönstret. Läget *Helt själv* frågar inte.
- **Maskering:** det MCP-servrarna svarar maskeras som vanligt. Filer och kommandon som modellen läser i din mapp maskeras inte.
- **Konton:** inloggningen görs av tillverkarnas egna program (`claude`, `codex` och `agy`), som Loriner erbjuder sig att installera i din hemkatalog. De ingår inte i bygget och uppdaterar sig själva.
- **NVIDIA-kortet får sova:** fönstret ritas av processorn.
- **Självständiga agenter:** under *Agenter* skapar du agenter med egna uppgifter, tider och minne, till exempel en som ser efter hur datorn mår varje dag. De kör som du och frågar om det de inte får göra. De är skilda från systemagenten och från [hälsokollen](#hälsokollen), som går av sig själv utan modell. Fönstret behöver vara öppet, om du inte slår på *Arbeta även när fönstret är stängt*: då kör `loriner-agents.service` i din egen systemd. Stäng av den med `loriner agents background off`.
- **Git:** *Ändringar* visar det som inte är sparat i en commit, och ett samtal kan få en egen arbetskopia i `~/.local/share/loriner/copies/`. Det kräver bara `git`.
- **Webbsökning:** modeller med API-nyckel, och den lokala, kan söka på webben när du har valt en tjänst under *Inställningar → Verktyg*. Det de söker efter skickas till tjänsten. Systemagenten får inte webbsökningen.
- **Grupper:** flera agenter kan dela en tavla med ärenden och arbeta samtidigt, och nås från Linear.
- **Webbläsaren:** agenterna kan använda en egen webbläsare. Den kräver Chromium, Chrome, Brave eller Edge som vanligt program. Ingen av dem ingår i bygget, och Firefox som Flatpak duger inte. Utan en sådan finns verktyget inte.
- **Gmail:** under *Inställningar → E-post* ansluter du med ett applösenord från Google. Loriner erbjuder sig att installera Himalaya i `~/.local/bin`; det ingår inte i bygget. Applösenordet ligger i `~/.local/share/loriner/keys.json`, läsbart bara för dig. Breven skickas till den modell du har valt och maskeras inte. Systemagenten får inte e-posten.
- **Terminalen:** `loriner run -m system "Varför är wifi långsamt?"`, och `loriner --help`.

## Hälsokollen

Agenten väntar inte på att du frågar. En gång i timmen, och fem minuter efter start, letar `ai-health.timer` efter sådant som är värt att titta på. Kollen frågar inte modellen. Den läser bara, och kör som användaren `ai` i en sandlåda utan nätverk.

| Kontroll | Fynd | Grad |
|---|---|---|
| Trasiga units | En unit i läget failed. En misslyckad paketinstallation från agenten (`ai-lpkg-*`) visas som "Installing … failed" | problem |
| Disk | Under 10 % ledigt på `/` eller `/boot/efi`. Under 5 % är det ett problem | varning eller problem |
| Kerneln | Den körande kernelns moduler är borta efter en uppdatering. Det är ett problem. Är en nyare kernel installerad är det en varning: starta om | problem eller varning |
| Paket | Paket som behöver byggas om, som `lpkg needs-rebuild`. Paket med nyare recept listas bara | varning, info |
| Snapshots | `require_snapshot = true` men snapshots fungerar inte. Då ändrar varken agenten eller lpkg något. `/var/log` eller `/var/cache` är vanliga kataloger i stället för egna subvolymer, så att varje snapshot behåller journalen och lpkg:s cache | varning, info |
| Krascher | Program som har dumpat core det senaste dygnet, ett fynd per program (`coredumpctl`) | varning |
| Batteri | Det rymmer under 70 % av ursprunglig kapacitet | info |
| btrfs | Filsystemets felräknare i `/sys/fs/btrfs/*/devinfo/*/error_stats`: checksummefel betyder skadade data och är ett problem, läs-, skriv- och flush-fel är en varning (se [Diskhälsa](#diskhälsa)) | problem eller varning |
| Minne | Ett program som systemd-oomd eller kernelns OOM-killer har stängt det senaste dygnet för att minnet tog slut, ett fynd per program (se [minne.md](minne.md)). Bara meddelanden som systemd själv har skrivit räknas, enligt journalens egna fält (`_PID=1`, eller användarens systemd i `user@UID.service/init.scope`), så ett program kan inte hitta på fynd | varning |
| Diskhälsa | En disk som enligt SMART håller på att gå sönder är ett problem: säkerhetskopiera nu. En NVMe som har förbrukat 90 % av sin livslängd, en disk med läsfel eller dåliga sektorer, eller en NVMe som var för varm vid kollen, är en varning. smartctl säger "FAILED" även när NVMe-disken bara var för varm, men hälsokollen skiljer på det. Visas inte om kollen är äldre än tre dagar, se [Diskhälsa](#diskhälsa) | problem eller varning |
| BIOS | Lenovo har en nyare BIOS än den installerade. Varning om ändringslistan nämner CVE-nummer, annars info. Ett fynd per ny version, och det försvinner när BIOS:en är uppdaterad. Info om kollen inte gått på tre veckor, se [BIOS-uppdateringar](#bios-uppdateringar) | varning eller info |
| Nya konfigurationer | `install-agent.sh` lämnade `agent.toml.new` eller goose `config.yaml.new` | info |
| Säkerhet | Installerade paket som LFS och BLFS säkerhetsmeddelanden gäller, ett fynd per paket (se [Säkerhetsmeddelanden](#säkerhetsmeddelanden)) | problem, varning eller info |
| Uppströms | Recept vars projekt har släppt en nyare version (`ai-upstream.timer`, en gång i veckan) | info |
| Brandvägg | nftables är installerat men `nftables.service` körs inte. Ett fel i regelfilerna syns som en trasig unit | varning |
| Säkerhetskopior | Ingen snapshot av `/home` på tre timmar är en varning. Ingen säkerhetskopia ännu, eller en okrypterad disk, är info. En säkerhetskopia äldre än en vecka är en varning, och påminnelsen kommer igen varje vecka | varning eller info |
| Skrivare | En skrivare som CUPS har stoppat är en varning när jobb väntar, annars info. Jobb som väntat över en timme på en skrivare som inte är stoppad är en varning | varning eller info |
| Flatpak-uppdateringar | Uppdateringar som väntar på Flathub (`ai-flatpak-updates.timer`, en gång om dagen). Visas inte om kollen är äldre än tre dagar | info |
| Flatpak | Flatpak-program är installerade men NVIDIA-tillägget för den laddade drivrutinen saknas, så programmen kan inte använda NVIDIA-kortet. Åtgärd: `flatpak update` | varning |
| Omstarter | Tjänster som fortfarande kör ersatta filer efter en uppdatering. Ett fynd för tjänsterna, ett för sessionen eller datorn (se [Omstarter efter uppdateringar](#omstarter-efter-uppdateringar)) | varning eller info |

Rapporten hamnar i `/var/lib/ai-health/report.json`. Allt i den har gått genom maskeringen, och den är läsbar för alla så att din session kan läsa den.

- **Notiser:** `ai-health-notify` är en systemd-enhet för användare och startas i varje grafisk session. Den startar när rapporten ändras och en gång vid inloggning.
  - Problem och varningar som är nya ger en notis. *Ask the agent* öppnar en terminal med `ai`, som får frågan om fyndet.
  - Ett fynd notifieras en gång. Försvinner det och kommer tillbaka blir det en ny notis.
  - Info-fynd ger ingen notis.
  - Bara användare i `ai-users` får notiser.
  - Notifieraren väntar upp till två minuter på att notisservern startar.
- **Appleten** visar samma fynd överst i popupen, och ikonen blir en varningstriangel.
- **Agenten** kan köra kollen själv med `health_check` i `systemd`-servern. Fråga till exempel `ai är något fel på datorn?`.
- **Kommandot:**
  ```bash
  ai-health                  # den senaste rapporten, med en föreslagen fråga per fynd
  ai-health check            # kör kollen nu (som du själv, utan att spara)
  sudo systemctl start ai-health   # kör kollen nu och spara rapporten
  journalctl -u ai-health          # om en kontroll misslyckas syns det här och i rapporten
  ```
- Notiserna stängs av per användare med `systemctl --user disable ai-health-notify.path ai-health-notify.service`, och helt med `sudo systemctl disable --now ai-health.timer`.

## Säkerhetsmeddelanden

Ett LFS-system har ingen distribution som skickar ut säkerhetsuppdateringar. I stället publicerar LFS- och BLFS-redaktörerna säkerhetsmeddelanden för paketen i böckerna, på <https://www.linuxfromscratch.org/advisories/>. Den gamla sidan `blfs/advisories/consolidated.html` uppdateras inte längre.

- **Hämtning:** `ai-advisories.timer` hämtar alla meddelanden en gång om dagen, cirka 2 MB. Har datorn varit avstängd hämtas de vid nästa start. Det är den enda delen som använder nätet. Den kör som `ai` och skriver bara `/var/lib/ai-advisories/advisories.json`.
- **Vilka meddelanden:** de för boken systemet byggdes från och senare. Boken läses från `/etc/lfs-release`, till exempel `13.1-systemd`. Meddelanden som publiceras efter att 13.2 släppts gäller fortfarande 13.1-paketen, så de tas också med.
- **Jämförelsen:** varje meddelande gäller ett paket. Texten är fri, så versionen som rättar felet hittas med några mönster: "update to foo-1.2.3 or later", "should update to 1.2.3", "foo-1.2.3 fixes", "fixed in 6.12.113, 7.2.10 and 7.3" (en per stabil serie). Den jämförs med versionen i lpkg-databasen, även för LFS-paket som registrerats med `lpkg adopt`. Namnen jämförs utan skiljetecken och stora bokstäver (`wpa_supplicant` hittar `wpa-supplicant`). Redaktörerna har stavat några paket på två sätt genom åren, så `freetype`/`freetype2`, `libsoup`/`libsoup3`, `tiff`/`libtiff`, `udisks`/`udisks2`, `rust`/`rustc` och `xorg-libraries`/`xorg-libs` hittar varandra (`ALIASES` i `advisories.py`).
  - **affected:** den installerade versionen är äldre. Nämner meddelandet flera stabila serier, som kernelns "6.12.113, 7.2.10 och 7.3", gäller versionen i den installerade serien. En serie som inte nämns räknas som drabbad under alla nämnda versioner och som rättad över dem. Ligger den mittemellan blir det **check**.
  - **check:** ingen jämförbar version står i texten, eller rättelsen är en patch för den installerade versionen, som glibc:s "upstream fixes". För paket från lpkg-recept visas det bara om paketet installerades före meddelandet. För handbyggda paket (`lpkg adopt`) visas det alltid, eftersom datumet för registreringen inte säger när paketet byggdes. Läs meddelandet, och kvittera det när du har åtgärdat det: `sudo ai-advisories ack sa-13.1-101 patchen inlagd`. Kvitteringarna står i `/etc/ai/advisories-acknowledged`, som agenten inte kan ändra.
- **Hälsokollen** gör ett fynd per paket. Är något meddelande Critical eller High blir fyndet ett problem, annars en varning. *Ask the agent* frågar om du är drabbad och hur du uppdaterar. Ett nytt meddelande för samma paket ger en ny notis. Har hämtningen inte lyckats på tre dagar blir det en varning.
- **Agenten** läser matchningarna och hela texten med CVE-numren via `security_advisories` i `packages`-servern.
- **Uppdatera:** finns ett nyare recept med rättelsen står det i fyndet, till exempel "Update: sudo lpkg upgrade openssl (4.1.1)". Då frågar *Ask the agent* om agenten ska installera den nu. `sudo lpkg upgrade` utan namn uppdaterar alla paket med nyare recept. Recept finns för de LFS-paket som berördes i december 2026, se [lpkg.md](lpkg.md#säkerhetsuppdateringar-av-lfs-paket). Bygger du i stället ett paket för hand enligt den nya boken, registrera den nya versionen med `lpkg adopt namn version`. Annars fortsätter fyndet att synas.
- **Namn:** meddelandenas paketnamn jämförs utan skiftläge och skiljetecken, så `dbus` hittar `d-bus`. Namn som skiljer sig mer står i `ALIASES` i `advisories.py`, till exempel `linux-kernel` → `linux`.

```bash
ai-advisories                         # meddelanden som gäller installerade paket
ai-advisories show sa-13.1-046        # hela texten
sudo ai-advisories ack sa-13.1-101 patchen inlagd   # åtgärdat: visa det inte mer
sudo systemctl start ai-advisories    # hämta nu (startar sedan hälsokollen)
```

## BIOS-uppdateringar

`ai-firmware.timer` kör `ai-firmware fetch` som användaren `ai` en gång i veckan och kör sedan hälsokollen. Det läser maskintypen (`/sys/class/dmi/id/product_name`, `83M0`) och den installerade BIOS-versionen (`bios_version`). Serienumret läses aldrig.

Sedan hämtar det tre filer från `download.lenovo.com` och inget annat:
1. Katalogen `catalog/83M0_Win11.xml`. Lenovos Windows-program läser samma katalog.
2. BIOS-paketets beskrivning, med version och datum.
3. Lenovos readme, med ändringslistan och CVE-numren.

Resultatet sparas i `/var/lib/ai-firmware/firmware.json`. Ingenting laddas ner eller flashas. Lenovo ger ut BIOS:en som ett Windows-program, och hur den installeras står i [vardag.md](vardag.md#firmware).

- **Varför inte LVFS:** LVFS har ingen BIOS för den här modellen, och dess id för system-firmware delas med en annan Lenovo-modell ([att-prova.md](att-prova.md) A20).
- **Andra datorer:** fungerar bara på Lenovo, där maskintypen är fyra tecken och versionerna har formen `RGCN36WW`. På andra datorer gör kollen ingenting.
- **Agenten** ser fyndet i hälsokollen, med Lenovos ändringslista. Den kan förklara vad uppdateringen rättar, men inte installera den.

## Omstarter efter uppdateringar

lpkg ersätter en fil genom att döpa om den nya versionen över den gamla. Ett program som redan kör behåller den gamla: den syns som `(deleted)` i `/proc/PID/maps`. Tills programmet startas om har det kvar felet som uppdateringen rättade.

- **`ai-restarts.service`** kör `ai-restarts --save` före varje hälsokoll. Den kör som root, eftersom bara root kan läsa andra användares `/proc/PID/maps`. Den har ingen annan behörighet än `CAP_SYS_PTRACE`, inget nätverk, och skriver bara `/run/ai-restarts/report.json`.
- **Vad som räknas:** program och bibliotek under `/usr`, `/opt`, `/lib` och `/bin` som har tagits bort eller ersatts. Filer i `/tmp`, `/dev/shm` och `memfd:` tas bort med flit och räknas inte.
- **Grupperat per systemd-enhet**, med vad som ska göras:

  | Vad | Gör så här |
  |---|---|
  | Systemtjänst som agenten får starta om | Agenten frågar om den ska starta om den (`restart_service` i `actions`) |
  | Systemtjänst på agentens spärrlista, till exempel `sshd` | `sudo systemctl restart sshd.service` |
  | En tjänst i din session, till exempel `pipewire` | `systemctl --user restart pipewire.service` |
  | Program i inloggningen (skrivbordet, en terminal över ssh) | Logga ut och in |
  | systemd själv (PID 1) | `sudo systemctl daemon-reexec` |
  | D-Bus, logind, inloggningsskärmen, journald | Starta om datorn |

- **Hälsokollen** gör en varning för tjänsterna och ett fynd för sessionen. Det senare är en varning om datorn behöver startas om, annars info. En rapport äldre än tre timmar räknas inte.
- **Efter agentens paketinstallationer** körs hälsokollen direkt (`OnSuccess=ai-health.service` på installationsjobbet), så fyndet syns genast.
- **`lpkg upgrade`** kör `ai-restarts` sist och skriver ut resultatet.

```bash
sudo ai-restarts           # vad som behöver startas om, för alla processer
ai-restarts                # bara dina egna processer
ai-restarts --json
```

## Lokal modell

Agenten behöver nätet för att nå Claude. Det är ett problem just när det är nätet som krånglar. Reserven är en egen modell på RTX 5060: llama.cpp:s `llama-server` med Vulkan, som fungerar med NVIDIA:s Vulkan-drivrutin och inte behöver CUDA.

```bash
lpkg install shaderc llama-cpp     # glslc för shaderna, sedan llama.cpp (Vulkan)
sudo ai-local fetch                # modellen i [local], 5,7 GB, kontrolleras mot sha256
sudo ai-local on                   # agenten byter till den lokala modellen
ai-local status
sudo ai-local off                  # tillbaka till leverantören i [provider]
```

- **Modellen** är Qwen3.5-9B i Q4_K_M (Apache-2.0). Den ryms i kortets 8 GB tillsammans med 32 000 tokens kontext och klarar verktygsanrop. Q4_K_M är den minsta kvantiseringen där verktygsanropen fortfarande håller. `ai-local models` listar modellerna som `fetch` känner till. De är låsta till en revision och en sha256, precis som recepten. En egen GGUF-fil anger du med sin sökväg i `[local] model`.
- **Grafikkortet:** `ai-llm.service` kör `ai-local serve`. Den väljer Vulkan-enheten vars namn innehåller `[local] gpu` (`NVIDIA`), så att modellen inte hamnar på iGPU:n. `ai-local devices` visar enheterna. Hittas inget NVIDIA-kort startar tjänsten inte, i stället för att tyst bli långsam på processorn. Det gäller också i grafikläget *Bara AMD*, och då säger felet det.
- **Ström:** modellen laddas ur efter `idle_unload` sekunder utan frågor (600), så att kortet kan somna. Nästa fråga laddar den igen på några sekunder. `ai-local off` stoppar servern helt.
- **`ai-local on`** gäller tills `ai-local off` eller nästa start. Flaggan ligger i `/run/ai-local`. Kommandot startar `ai-llm`, väntar tills modellen är laddad och startar sedan om `ai-goose` med den lokala modellen. Pågående samtal börjar om. [Hälsokollen](#hälsokollen) påminner om att den lokala modellen används. Om `ai` inte får något svar föreslår den `sudo ai-local on`.
- **Resonemang:** Qwen3.5 tänker först och svarar sedan. På laptopen tog det 15–55 s per svar (A10 i [att-prova.md](att-prova.md)). Därför är `reasoning = "off"` standard: modellen svarar direkt. `"on"` ger bättre svar på svåra frågor men tar längre tid. En server som redan kör läser inställningen först efter `sudo systemctl restart ai-llm`.
- **Alltid lokalt:** `[provider] type = "local"` och `systemctl enable --now ai-llm`.
- **Sandlådan:** `llama-server` läser en stor binärfil och har ett HTTP-API. Den kör därför som en egen användare, `ai-llm`, utan åtkomst till agentens hemligheter. Den lyssnar bara på `127.0.0.1` och får inte nå nätet (`IPAddressDeny=any`). Den kommer bara åt grafikkortets enheter. Den är byggd utan HTTPS och startas med `--offline`, så den hämtar aldrig något själv.
- **Begränsning:** en modell med 9 miljarder parametrar är mycket svagare än Claude. Den duger till att läsa loggar, se vad som är fel med nätverket och starta om en tjänst. Låt större ändringar vänta tills nätet är tillbaka.

```toml
[local]
model = "qwen3.5-9b"     # eller en sökväg till en .gguf-fil
port = 8080
context = 32768
gpu = "NVIDIA"           # "" = alla enheter
idle_unload = 600        # -1 = ladda aldrig ur
reasoning = "off"        # "on" = tänk först, "auto" = modellens mall avgör
```

## Leverantörer

```toml
[provider]
type = "anthropic"            # Claude via Anthropics API
model = "claude-opus-5-5"
```
```toml
[provider]
type = "openai-compatible"    # OpenAI, OpenRouter, vLLM, LiteLLM …
model = "<modellnamn>"
base_url = "https://api.example.com"
base_path = "v1/chat/completions"
```
```toml
[provider]
type = "local"                # alltid den lokala modellen, se nedan
```

**Lokal leverantör utan API-nyckel.** Med `type = "local"` används den lokala modellen i `[local]`. Enheten kräver annars credential-filen `api-key`. Skapa en drop-in med `systemctl edit ai-goose`:
```ini
[Service]
LoadCredentialEncrypted=
LoadCredentialEncrypted=goose-secret:/etc/ai/credentials/goose-secret.cred
```

**API-nyckel för Claude.** Skapa en nyckel i Claude Console och lagra den med `ai-set-key`. Nyckeln skrivs aldrig i klartext till disk, utan läses från `$CREDENTIALS_DIRECTORY` när tjänsten startar.

**TPM.** `systemd-creds encrypt` binder hemligheten till både värdnyckeln och TPM:en, men bara om TPM2 är tillgängligt när den körs (`systemd-creds has-tpm2`). Det kräver TPM-drivrutinen i kerneln och systemd byggt med tpm2-tss, se bygglistan fas 3. Hemligheter som skapades innan dess är bara bundna till värdnyckeln. Kör då `ai-set-key` igen. För `goose-secret`: ta bort `/etc/ai/credentials/goose-secret.cred` och kör `sudo /usr/libexec/ai-firstboot`.

## Säkerhetsmodell

Harnessen räknas som **obetrodd**. En loggrad eller webbsida kan innehålla instruktioner (prompt injection), så säkerheten får inte bero på att modellen beter sig väl.

1. **Sandlådan** i `ai-goose.service`:
   - användaren `ai` saknar privilegier och capabilities (`NoNewPrivileges`)
   - `ProtectSystem=strict` och `ProtectHome=yes`
   - agenten får bara skriva till `/var/lib/ai`
   - systemanrop filtreras
2. **Läsande verktyg** (som `ai-mcp-systemd`) är markerade `readOnlyHint`. I läget `smart_approve` körs de utan att fråga, i `approve` frågar goose ändå (se nedan).
3. **Skrivande verktyg** (servrarna `actions` och `changes`) går via polkit. Regeln `50-ai-actions.rules` säger ja till exakt det agenten får göra och nej till allt annat som systemd och NetworkManager frågar polkit om. Regeln `50-ai-changes.rules` räknar upp de filer agenten får ändra och de paket den inte får installera. Sist kommer `99-ai-deny.rules`, som säger nej till allt annat (se "Allt annat nekas" nedan). Användaren `ai` har ingen session, så den kan aldrig få en lösenordsdialog. Dessutom frågar `ai` dig före varje anrop (i båda lägena `approve` och `smart_approve`), om du inte har gett verktyget ett [stående godkännande](#stående-godkännanden).
   - `actions` ändrar inga filer, så ingen snapshot tas.
   - `changes` skriver aldrig själv. Root-hjälparen `ai-changesd` tar en snapshot först, och varje ändring sparas så att den kan ångras.
4. **Maskering av känslig data** sker i varje MCP-server innan utdata lämnar datorn.
5. **Spårbarhet:** MCP-servrarna loggar varje verktygsanrop med namn och argument (`ai-mcp-systemd: tool=… args=…`) direkt till journalen. Läs dem med `journalctl -u ai-goose -t ai-mcp-systemd`.

Riskklasser:

| Klass | Exempel | Policy |
|---|---|---|
| Läsa | loggar, status, paketlista | Automatiskt |
| Ångringsbart | starta om en tjänst, ansluta till ett sparat wifi | Du bekräftar i `ai`, polkit-regeln begränsar vad som går |
| Systemändring | installera paket, ändra i `/etc` | Du bekräftar i `ai`. polkit-regeln begränsar vilka filer och paket, en snapshot tas först, och ändringen kan ångras |
| Destruktivt | partitionera, ta bort användare | Agenten får bara föreslå kommandot |

## MCP-servern `systemd`

| Verktyg | Beskrivning |
|---|---|
| `system_state` | running/degraded, antal trasiga units, kernelversion |
| `failed_units` | Units i läget failed. Börja här vid fel |
| `list_units` | Filtrera på läge och typ |
| `unit_status` | Egenskaper, exitstatus, beroenden och senaste loggrader |
| `journal` | Filtrera på unit, prioritet, tid (`-2h`, `today`), boot (0, -1), regex, eller bara kernelmeddelanden |
| `boot_performance` | Hur lång tid boot tog, och de långsammaste units |
| `health_check` | Kör [hälsokollen](#hälsokollen) nu och ger fynden med allvarlighetsgrad och en föreslagen fråga |

Den kan testas fristående, till exempel med `npx @modelcontextprotocol/inspector /opt/ai/venv/bin/ai-mcp-systemd`.

## MCP-servern `packages`

| Verktyg | Beskrivning |
|---|---|
| `list_packages` | Installerade paket och versioner, filtrera med jokertecken (`cosmic-*`) |
| `package_info` | Version, beskrivning, beroenden och antal filer |
| `package_files` | Paketets filer (högst 500) |
| `file_owner` | Vilket paket som installerade en fil |
| `verify_package` | Jämför filerna med kontrollsummorna från installationen: saknade och ändrade filer, konfigurationsfiler för sig. Returnerar aldrig filinnehåll, och hoppar över sökvägar i `never_read` |
| `needs_rebuild` | Paket byggda mot en annan version av ett beroende, till exempel `nvidia-open` efter en kerneluppdatering |
| `available_updates` | Installerade paket vars recept har en annan version (efter `git pull` i `/usr/src/ai-native-lfs`) |
| `flatpak_apps` | Flatpak-program och runtimes installerade för hela systemet, om NVIDIA-tillägget stämmer med drivrutinen (se [flatpak.md](flatpak.md#nvidia)) och vilka uppdateringar som väntar på Flathub |
| `security_advisories` | LFS/BLFS-säkerhetsmeddelanden som gäller installerade paket, eller hela texten för ett meddelande (`sa-13.1-046`). Se [Säkerhetsmeddelanden](#säkerhetsmeddelanden) |

Servern läser `/var/lib/lpkg/db.sqlite` direkt i läsläge, eftersom sandlådan gör filsystemet skrivskyddat och `lpkg` självt skapar sina tabeller vid start. Paket som byggts för hand och registrerats med `lpkg adopt` syns, men har ingen fillista.

## MCP-servern `network`

| Verktyg | Beskrivning |
|---|---|
| `network_status` | NetworkManager igång, anslutningsstatus (full, begränsad, portal, ingen), wifi på/av och alla enheter |
| `device_details` | En enhet: drivrutin och firmware, anslutning, IP-adresser, gateway, DNS |
| `connections` | Sparade anslutningar: typ, enhet, automatisk anslutning, aktiv |
| `connection_details` | En sparad anslutning: IP-metod, DNS, wifi-nät och säkerhetstyp |
| `wifi_networks` | Näten från senaste skanningen (ingen ny skanning): det anslutna med namn, övriga bara med signal, kanal och säkerhet |
| `firewall` | Brandväggen: om `nftables.service` är igång, regelfilerna, öppnade portar och varje lyssnande port med vem som når den, se [brandvagg.md](brandvagg.md#agenten) |

Integritet:
- `nmcli` körs aldrig med `--show-secrets`.
- Inställningarna för en sparad anslutning filtreras dessutom mot en lista med tillåtna nycklar. Allt som heter något med psk, password, secret, wep-key eller private-key tas bort.
- MAC-adresser och BSSID tas också bort, eftersom de identifierar datorn och routern.
- Grannarnas wifi-nät visas utan namn.
- Allt passerar maskeringen innan det når modellen.

## MCP-servern `hardware`

| Verktyg | Beskrivning |
|---|---|
| `pci_devices` | PCI-enheter med namn (från hwdata), drivrutin och strömläge. `only_without_driver` visar bara de som saknar drivrutin |
| `gpus` | Grafikkorten: drivrutin, vilket som har skärmen (`boot_vga`), och om kortet är vaket eller sover (`runtime_pm`). NVIDIA-kortet ska vara `suspended` när inget program använder det. `graphics_mode` är [grafikläget](nvidia-hybrid.md#grafiklägen): i `amd` är NVIDIA-kortet avstängt och syns inte i listan |
| `usb_devices` | USB-enheter med tillverkare, produkt, hastighet och drivrutiner |
| `temperatures` | Temperaturer och fläktar från hwmon (k10temp, amdgpu, nvme, ...) |
| `battery` | Laddning, status, hälsa (full kapacitet mot ursprunglig), cykler och effekt. Dessutom laddläget (`charge_mode`: `standard`, `long-life` eller `fast`), laddgränsen i procent där datorn har en, och inställningen i `/etc/battery-charge.conf`, se [Batteriet](#batteriet) |
| `radios` | Wifi och Bluetooth i rfkill: avstängda i mjukvara eller hårdvara |
| `power` | Lenovos plattformsprofil (low-power, balanced, performance) och CPU:ns governor och energiläge |
| `memory_and_disk` | Minne, swap och ledigt utrymme på `/` och `/boot/efi`. Dessutom minnestrycket (PSI, det systemd-oomd agerar på), varje swap-enhet med prioritet och zram:s komprimering |
| `disk_health` | Diskarnas SMART-värden från den dagliga kollen: godkänd eller inte, hur mycket av NVMe-diskens livslängd som är förbrukad, reservblock, läsfel, skrivna TB, temperatur och drifttimmar. Serienummer sparas aldrig |
| `printers` | Skrivarna i CUPS: standardskrivaren, om varje skrivare är ledig, skriver ut eller är stoppad och varför (`media-empty`, `offline-report` …), om den tar emot jobb, och väntande jobb. Dokumentens namn visas aldrig |

Allt läses direkt ur `/sys` och `/proc`. Program som `lsusb`, `sensors` och `nvidia-smi` öppnar enhetsfiler i `/dev`, och de döljs av sandlådan (`PrivateDevices=yes`). Serienummer och MAC-adresser läses aldrig. NVIDIA-kortets temperatur syns inte här, eftersom den bara går att läsa via NVIDIA:s egna verktyg.

Prova servrarna på riktig hårdvara med [`tools/provning/prova-mcp.py`](../tools/provning/prova-mcp.py).

## MCP-servern `actions`

Det enda agenten får ändra. Varje anrop kräver en anledning (`reason`), som loggas i journalen tillsammans med argumenten. Verktygen är inte märkta som läsande, så `ai` frågar dig först i både `approve` och `smart_approve`. Vill du slippa frågan, till exempel för omstarter, ger du ett stående godkännande: `sudo ai-approvals allow restart_service`.

| Verktyg | Vad det gör |
|---|---|
| `restart_service` | `systemctl restart` för en tjänst som inte står på spärrlistan. Ger tillbaka tillståndet efteråt |
| `connect_network` | Ansluter en sparad NetworkManager-anslutning, till exempel ett känt wifi, en trådad profil eller ett VPN |
| `disconnect_network` | Kopplar från en sparad anslutning, som ändå finns kvar |
| `rescan_wifi` | Ber NetworkManager söka efter wifi. Ändrar ingenting och körs utan att fråga i `smart_approve` |
| `set_power_profile` | Byter energiprofil i power-profiles-daemon: `power-saver`, `balanced` eller `performance`. Samma val som i COSMIC:s panel. Ger tillbaka den aktiva profilen och vilka som finns |

**Polkit-regeln** `/etc/polkit-1/rules.d/50-ai-actions.rules` gäller bara användaren `ai`:

- `org.freedesktop.systemd1.manage-units` med verbet `restart` eller `try-restart`, för en `.service` som inte står på spärrlistan. systemd skickar enhetens riktiga namn, så ett alias tar sig inte förbi listan.
- `org.freedesktop.NetworkManager.network-control` (ansluta och koppla från) och `wifi.scan`.
- `org.freedesktop.UPower.PowerProfiles.switch-profile` (byta energiprofil). Att hålla en profil (`hold-profile`) nekas.
- Allt annat från systemd och NetworkManager nekas:
  - starta, stoppa och aktivera enheter
  - ändra eller skapa anslutningar
  - stänga av nätverket eller wifi

**Spärrlistan** gäller tjänster som agenten inte får starta om, eftersom de skulle stänga av den själv, logga ut dig eller släppa in någon:

- `ai-*` (agenten själv och snapshot-hjälparen)
- D-Bus och polkit
- `systemd-*`, utom `networkd`, `resolved` och `timesyncd`
- inloggningsskärmen (`display-manager`, `greetd`, `cosmic-greeter*`)
- getty, `user@`, sshd, `emergency` och `rescue`

Listan finns bara i regeln. `ai-mcp-actions` läser den ur en läsbar kopia i `/usr/share/ai/`, eftersom `rules.d` inte är läsbar för `ai`. Därför kan servern och polkit aldrig vara oense. Servern nekar ändå först, så att agenten får ett tydligt svar med kommandot du kan köra själv.

**Allt annat nekas.** Regeln `/etc/polkit-1/rules.d/99-ai-deny.rules` körs efter de andra, eftersom polkit läser reglerna i namnordning. Den säger nej till varje åtgärd från `ai` som ingen tidigare regel har tagit ställning till. Utan den skulle sådana åtgärder falla tillbaka på tjänstens egna standardval. De flesta kräver lösenord, och det kan `ai` aldrig ge. Men några säger ja till alla, och en tjänst som installeras senare (UDisks, fwupd, BlueZ och så vidare) skulle då ge agenten förmågor som ingen valt. Nu måste varje ny förmåga stå i en regel.

Undantagen är `org.freedesktop.Flatpak.appstream-update` och `metadata-update`, som får sina standardval, eftersom `ai-flatpak-updates.timer` kör `flatpak remote-ls` som `ai`. Andra användare påverkas inte. Testet `agent/tests/test_polkit_rules.py` kör alla regler i samma ordning som polkit. Provat mot riktig polkitd i en container: utan regeln får `ai` svaret "kräver lösenord" för till exempel avstängning, klockan, värdnamnet och Flatpak-installation, och med den blir svaret nej. Det agenten får göra är fortfarande tillåtet, och en annan användare får samma svar som förut.

**Inte med avsikt:**

- **Nya nätverk:** ett lösenord skulle gå genom modellen, så nya nätverk lägger du till själv.
- **Paketinstallation och ändringar i `/etc`:** de görs av servern [`changes`](#mcp-servern-changes), som tar en snapshot först.

## MCP-servern `changes`

Ändrar konfigurationsfiler i `/etc` och installerar paket. Agenten skriver aldrig själv: varje ändring går genom root-hjälparen `ai-changesd`, som tar en snapshot först och sparar ändringen så att den kan ångras.

| Verktyg | Vad det gör |
|---|---|
| `read_config` | Läser en textfil under `/etc`, med hemligheter maskerade. Säger om agenten får ändra filen (läser) |
| `writable_files` | Vilka filer agenten får ändra och vilka paket den inte får installera (läser) |
| `edit_config` | Byter ut en exakt textbit, som måste finnas precis en gång i filen, mot ny text (ändrar) |
| `create_config` | Skapar en ny fil, till exempel en drop-in som `/etc/systemd/logind.conf.d/50-ai.conf`. Saknade kataloger skapas (ändrar) |
| `list_changes` | De senaste ändringarna: fil, anledning, vem och snapshot (läser) |
| `undo_change` | Lägger tillbaka filen som den var före en ändring. En fil som ändringen skapade tas bort (ändrar) |
| `install_package` | Bygger och installerar, eller uppgraderar, ett paket från lpkg-recepten (ändrar) |
| `package_job` | Hur en installation går: pågår, klar eller misslyckad, med de sista loggraderna (läser) |

**Vilka filer.** Polkit-regeln `/etc/polkit-1/rules.d/50-ai-changes.rules` räknar upp dem i `AI_WRITABLE_FILES`:

- drop-ins för journald, logind, resolved, timesyncd och sleep (`/etc/systemd/<namn>.conf.d/*.conf`)
- `/etc/NetworkManager/conf.d/*.conf`
- `/etc/bluetooth/main.conf` och `input.conf`
- `/etc/xdg/mimeapps.list`, `/etc/locale.conf` och `/etc/vconsole.conf`
- `/etc/battery-charge.conf` (laddgränsen, se [Batteriet](#batteriet))

Det är filer som bara ställer in något. En fil som kan peka ut ett program att köra ger root till den som skriver i den, till exempel unit-filer, udev-regler, `modprobe.d`, `profile.d`, autostart och PAM. Sådana står i `AI_PROTECTED_FILES`, som alltid vinner. Några av dem är dessutom spärrade i koden, vad regeln än säger: `/etc/ai`, polkit, sudoers, PAM, `passwd`/`shadow`, `/etc/systemd/system`, udev, `profile.d` och `ld.so`. Vill du ge agenten fler filer lägger du till dem i regeln och i kopian i `/usr/share/ai/`.

**En ändring, steg för steg** (`edit_config`, `create_config`, `undo_change`):

1. MCP-servern kontrollerar sökvägen mot regelns listor och vägrar text som innehåller `[REDACTED]`. Det är en maskerad hemlighet och inte filens riktiga text.
2. Begäran går till `ai-changesd` via `/run/ai-changes.sock`, som bara root och gruppen `ai` kan öppna.
3. Hjälparen kontrollerar sökvägen igen:
   - den ligger under `/etc`
   - ingen del av den är en symbolisk länk
   - filen är en vanlig UTF-8-fil på högst 256 KiB
   - den står inte i `[privacy] never_read`
   - den står i regelns lista
4. Hjälparen frågar polkit (`pkcheck`) om åtgärden `lfs.ainative.changes.edit-file` med sökvägen som detalj. **polkit avgör.** Regeln säger ja bara för användaren `ai` och tillåtna filer. Andra användare får den vanliga lösenordsfrågan.
5. En btrfs-snapshot tas. Gör agenten flera ändringar inom en minut delar de på samma snapshot, som då är från före alla. Går det inte att ta en snapshot görs ingen ändring, om du inte har satt `require_snapshot = false` (se nedan).
6. Filen skrivs atomärt, med samma ägare och rättigheter som förut. Nya filer får root och 0644.
7. Ändringen sparas i `/var/lib/ai-changes/<id>/`: `info.json` (läsbar), samt den gamla filen (bara för root) och diffen (läsbar för alla om filen själv är det, annars bara för root). De 200 senaste sparas.
8. Agenten får tillbaka diffen, maskerad. Hjälparen loggar varje anrop: `journalctl -u 'ai-changes@*'`.

**Ändringar görs genom att byta ut text**, inte genom att skriva hela filer. `read_config` maskerar hemligheter, och en hel fil som skrevs tillbaka skulle ersätta dem med `[REDACTED]`. Med `edit_config` rörs bara raderna som byts ut. Agenten är instruerad att hellre skapa en drop-in än att ändra en fil som distributionen äger.

**Ångra.** `undo_change` eller `sudo ai-changes undo <id>` lägger tillbaka filen. Det vägras om filen har ändrats sedan dess, eftersom den ändringen annars skulle försvinna. Snapshoten finns också kvar för en större återställning.

```bash
ai-changes                         # alla ändringar, äldst först
sudo ai-changes show <id>          # diffen
sudo ai-changes undo <id>          # tillbaka som före ändringen
```

**Paket.** `install_package` frågar polkit om `lfs.ainative.changes.install-package` med paketnamnet som detalj. Det fungerar så här:

- Bara recept i lpkg:s receptkatalog kan installeras (`[changes] recipes`, förval `/usr/src/ai-native-lfs/recipes`).
- Regeln nekar kerneln, `linux-firmware`, NVIDIA-drivrutinerna och goose. De kräver omstart och bootloadern, eller så är det agenten själv.
- Ett bygge kan ta en timme. Därför startar hjälparen `lpkg install <namn>` som en egen systemenhet, `ai-lpkg-<namn>-<tid>.service`, med `systemd-run` och låg prioritet (`Nice=10`, idle-I/O). Agenten följer den med `package_job`.
- lpkg tar själv en snapshot före installationen. Med `require_snapshot = true` startas inget om snapshot-uppsättningen saknas.
- Bara en installation åt gången.
- Följ en installation själv med `journalctl -u 'ai-lpkg-*' -f`.

**Inställningar** i `/etc/ai/agent.toml`:

```toml
[changes]
require_snapshot = true        # false: tillåt ändringar utan snapshot (t.ex. prov utan btrfs)
lpkg = "/usr/bin/lpkg"
recipes = "/usr/src/ai-native-lfs/recipes"
```

Agenten kan inte ändra `agent.toml` eller polkit-reglerna, så den kan inte heller vidga sina egna rättigheter.

## Snapshots

Snapshots tas av `/` (subvolymen `@`) och läggs i subvolymen `@snapshots`, monterad på `/.snapshots`:

```
/.snapshots/20261210-093034/snapshot     skrivskyddad kopia av /
/.snapshots/20261210-093034/info.json    tid, beskrivning, vem (agent, lpkg eller användarnamn), kernel
```

`@snapshots` ligger bredvid `@` på btrfs-volymens toppnivå, inte inuti den. Därför finns alla snapshots kvar efter en återställning. `/home` och `/boot/efi` ingår inte. `/home` har egna snapshots varje timme, se [Säkerhetskopior](#säkerhetskopior). Subvolymer inuti `@`, som `/var/log`, `/var/cache` och `/var/lib/flatpak`, ingår inte heller: snapshoten har en tom katalog där, och `ai-snapshot changes` går inte in i dem.

**Kontrollera uppsättningen:** `sudo ai-snapshot check`. Den säger också till om `/var/log` eller `/var/cache` inte är egna subvolymer.

**Göra om en katalog till en subvolym i efterhand**, om systemet installerades innan bygglistan skapade dem. Gör det i konsolen utan skrivbordet (Ctrl+Alt+F3), eftersom journald och andra tjänster har filer öppna i `/var/log`:

```bash
sudo systemctl isolate multi-user.target
sudo systemctl stop systemd-journald.socket systemd-journald-dev-log.socket systemd-journald.service
d=/var/log                                  # eller /var/cache
sudo mv $d $d.old && sudo btrfs subvolume create $d
sudo cp -a --reflink=auto $d.old/. $d/      # delar data där det går (inte journalens NOCOW-filer)
sudo rm -r $d.old && sudo reboot
``` Fstab-raden finns i bygglistan fas 2.

### Vad agenten får göra

| Verktyg | Vad det gör |
|---|---|
| `list_snapshots` | Listar snapshots (läser) |
| `snapshot_changes` | Visar filer under en katalog som lagts till, tagits bort eller ändrats sedan en snapshot. Jämför typ, storlek och tid, läser aldrig innehåll. Hoppar över `never_read`. Förval `/etc` (läser) |
| `create_snapshot` | Tar en snapshot, med en beskrivning av varför (ändrar) |
| `backup_status` | När `/home` senast fick en snapshot och när den senaste säkerhetskopian gjordes. Inga filnamn (läser) |

Agenten har inga rättigheter att ta snapshots själv. `create_snapshot` skickar därför en begäran till `ai-snapshotd` via `/run/ai-snapshot.sock`, och den hör bara till root och gruppen `ai`. Hjälparen gör följande:

1. Tar reda på vilken process som ringer (`SO_PEERCRED`) och frågar polkit med `pkcheck` om den får utföra `lfs.ainative.snapshot.create`.
2. Regeln `/etc/polkit-1/rules.d/50-ai-snapshot.rules` säger ja för användaren `ai` och bara för den åtgärden. Användaren `ai` har ingen inloggning och kan inte svara på en lösenordsfråga.
3. Om polkit säger ja tas snapshoten. Agenten får ta högst en per minut, och bara agentens tio senaste sparas. Äldre agent-snapshots tas bort, men dina rörs aldrig.
4. Varje anrop loggas: `journalctl -u 'ai-snapshot@*'`.

Hjälparen kan inget annat än att skapa. **Ta bort och rulla tillbaka kan bara du.** Agenten är instruerad att i stället ge dig kommandot.

I läget `approve` frågar `ai` dig innan `create_snapshot` körs, precis som för andra verktyg.

### Kommandot `ai-snapshot`

```bash
ai-snapshot list
ai-snapshot changes 20261210-093034 /etc     # + tillagd, - borttagen, ~ ändrad
sudo ai-snapshot create "före byte av grafikdrivrutin"
sudo ai-snapshot delete 20261210-093034
sudo ai-snapshot rollback 20261210-093034    # gäller från nästa start
```

**lpkg tar en snapshot före varje `install` och `remove`** som ändrar `/`. De märks `lpkg` i `ai-snapshot list`, och lpkg:s 20 senaste sparas. Se [lpkg.md](lpkg.md#snapshot-före-ändringar).

**Rollback** ändrar ingenting i det system som körs. På btrfs-volymens toppnivå blir en skrivbar kopia av snapshoten den nya `@`, och den nuvarande `@` döps om till `@.pre-rollback-<tid>`. Starta om. Gick det fel kan du byta tillbaka på samma sätt från en live-USB.

Subvolymer inuti `@`, som `/var/log`, `/var/cache`, `/var/lib/flatpak` och `/nix`, följer med som de är nu: den nya `@` får en skrivbar kopia av dem i stället för snapshotens tomma katalog. Journalen och dina Flatpak-program finns alltså kvar efter en återställning. Kommandot skriver ut vilka som följde med. Några förs inte över, och kommandot säger var de finns kvar:

- där snapshoten har riktiga filer på samma plats (subvolymen skapades efter snapshoten, där det förut låg en vanlig katalog)
- skrivskyddade subvolymer
- subvolymer där någon katalog på vägen dit kan ändras av andra än root, som i `/var/tmp`. En användare kunde annars byta ut en katalog mot en symlänk precis innan root tar kopian.

Under återställningen monteras btrfs-volymens toppnivå i en katalog som bara root kommer åt. Går något fel tas den halvfärdiga nya roten bort och ingenting ändras.

**För hand, när datorn inte startar.** Starta från USB-minnet ([installation.md](installation.md#räddning)), som är samma system med btrfs-progs, och gör samma sak. Här kan subvolymerna flyttas i stället för att kopieras, eftersom systemet inte körs:

```bash
sudo mount -o subvolid=5 /dev/<rot> /mnt && cd /mnt
ls @snapshots                                   # välj <id>
sudo btrfs subvolume snapshot @snapshots/<id>/snapshot @.rollback
for sv in var/log var/cache var/lib/flatpak nix; do       # nästlade subvolymer: btrfs subvolume list -o @
    [ -d "@/$sv" ] || continue
    sudo rmdir "@.rollback/$sv" 2>/dev/null     # snapshotens tomma katalog
    sudo mkdir -p "@.rollback/$(dirname "$sv")"
    sudo mv -T "@/$sv" "@.rollback/$sv"
done
sudo mv @ "@.pre-rollback-$(date +%Y%m%d-%H%M%S)" && sudo mv @.rollback @
cd / && sudo umount /mnt
```

`mv -T` vägrar hellre än att lägga subvolymen inuti en katalog som snapshoten har filer i.

Ta bort den gamla roten när du är nöjd. Den kan innehålla kvar egna nästlade subvolymer, så använd `-R`:

```bash
sudo mount -o subvolid=5 /dev/<rot> /mnt
sudo btrfs subvolume delete -R /mnt/@.pre-rollback-<tid>
sudo umount /mnt
```

GRUB behöver inte ändras, eftersom den startar subvolymen som heter `@`.

**Befintlig installation:** `install-agent.sh` skriver inte över gooses `config.yaml`, eftersom goose själv skriver i den. Är den repots version ändrad läggs den nya bredvid som `config.yaml.new`. För in avsnitten `packages`, `network`, `hardware`, `snapshot`, `actions` och `changes` därifrån för hand.

## Säkerhetskopior

Snapshots av `/` skyddar systemet mot dåliga ändringar. De skyddar inte dina filer, och inget på laptopens disk överlever att disken går sönder. `ai-backup` lägger till två saker.

### Snapshots av `/home` varje timme

`ai-home-snapshot.timer` tar en skrivskyddad snapshot av `/home` varje timme, i `/.snapshots/home/<id>/snapshot`. Den ligger i samma `@snapshots` som snapshots av `/`.

- **Sparas:** en per timme det senaste dygnet, en per dag den senaste veckan och en per vecka den senaste månaden. Det blir högst omkring 35.
- **Plats:** en snapshot kostar bara det som ändrats sedan dess. Men en stor fil som du tar bort ligger kvar i upp till en månad. Behöver du platsen: `sudo ai-backup list` och `sudo btrfs subvolume delete`, eller vänta.
- **Undantag:** en underliggande subvolym kommer inte med. Gör `~/.cache` och spelbibliotek till subvolymer, så hamnar de varken i snapshots eller kopior:
  ```bash
  mv ~/.cache ~/.cache.old && btrfs subvolume create ~/.cache && cp -a ~/.cache.old/. ~/.cache/ && rm -rf ~/.cache.old
  ```
- **Bara root:** `/.snapshots/home` har läget 0700. Agentens tjänster döljer `/home` (`ProtectHome=`), och en läsbar kopia skulle ta bort det skyddet. `ai-goose.service` har dessutom `InaccessiblePaths=/.snapshots/home`.
- **Hämta tillbaka en fil:** enklast i [Stowfold](#tidigare-versioner-av-dina-filer). Med `ai-backup restore` hamnar kopian bredvid originalet, med ägare och rättigheter. Ingenting skrivs över. Root kopierar först till en egen katalog i `/home` och flyttar sedan in kopian i en katalog som öppnats utan att följa symlänkar. En sökväg genom en symlänk vägras, så ge den riktiga sökvägen.
  ```bash
  sudo ai-backup list                                       # snapshots av /home
  sudo ai-backup restore 20261211-090000 ~/Dokument/plan.txt
  # → /home/du/Dokument/plan.txt.restored-20261211-090000
  ```

### Tidigare versioner av dina filer

I filhanteraren Stowfold visar *Tidigare versioner…* (högerklick eller Ctrl+Shift+H) en fil eller mapp som den var i ögonblicksbilderna av `/home`, vad som skiljer från idag, och en knapp som återställer. Filen som finns idag hamnar i papperskorgen, och Ctrl+Z ångrar.

`/.snapshots/home` är fortfarande stängd för alla utom root. En liten hjälpare öppnar bara det som är ditt:

1. Stowfold ansluter till `/run/ai-history.sock`. systemd startar `ai-historyd` för just den anslutningen.
2. Hjälparen frågar kärnan vem som ansluter. Användaren `ai` och systemkonton nekas.
3. Den byter till den användaren och släpper sina rättigheter. Först därefter öppnar den hemkatalogen i varje ögonblicksbild, så att vanliga filrättigheter gäller.
4. Den lämnar över katalogerna, öppnade och skrivskyddade, och avslutas.

Stowfold får alltså läsa samma filer som du själv kunde läsa då. Inget lösenord behövs, för det är dina egna filer.

```bash
systemctl status ai-history.socket        # ska vara aktiv (listening)
journalctl -t ai-historyd                 # vem som har frågat, och antalet ögonblicksbilder
```

### Kopior till en extern disk

En btrfs-disk med etiketten `ai-backup` får en kopia av `/` och `/home` med `btrfs send`/`receive`. Första gången kopieras allt, sedan bara det som ändrats. `ai-backup.service` startar när disken kopplas in (udev-regeln `90-ai-backup.rules`) och en gång om dagen om den sitter i (`ai-backup.timer`). Utan disken gör den ingenting.

**Förbered disken en gång.** Kryptera den: kopian innehåller `/etc/shadow`, nycklar och alla dina filer.

```bash
sudo cryptsetup luksFormat /dev/sdX                  # HELA disken skrivs över
sudo cryptsetup open /dev/sdX ai-backup
sudo mkfs.btrfs -L ai-backup /dev/mapper/ai-backup
sudo cryptsetup close ai-backup
```

Koppla sedan in disken och lås upp den i skrivbordet (COSMIC frågar efter lösenordet). Registrera den en gång:

```bash
sudo ai-backup enroll      # den inkopplade disken med etiketten ai-backup blir säkerhetskopians disk
```

Etiketten kan vem som helst sätta på ett USB-minne. Därför kopierar `ai-backup` bara till filsystemet med det registrerade UUID:t. En annan disk med samma etikett ger ett fel, och ingenting kopieras till den. Byter du disk kör du `enroll` igen.

Nästa gång du kopplar in och låser upp disken startar kopian av sig själv. Följ den med `journalctl -fu ai-backup`. När den är klar kör hälsokollen, och `ai-backup` visar resultatet:

```
Home snapshots: 31, newest 2026-12-11T09:00:02+01:00
Last backup: 2026-12-11T09:12:40+01:00 to ai-backup: root 20261211-091240 (incremental), home 20261211-091241 (incremental), 812.5 GB free
Backup disk: attached
```

- **På disken:** `<värdnamn>/root/<id>/snapshot` och `<värdnamn>/home/<id>/snapshot`, var och en med `info.json`. Flera datorer kan dela disk.
- **Sparas på disken:** en per dag i två veckor, en per vecka i två månader och en per månad i ett år.
- **Inkrementellt:** den senaste kopierade snapshoten av `/` och av `/home` ligger kvar på laptopen (märkt `backup`) som utgångspunkt för nästa gång. Saknas den på disken kopieras allt igen.
- **Avbrutet:** en kopia utan `info.json` är ofullständig och tas bort nästa gång.
- **Monteringen:**
  - Tjänsten monterar disken i sin egen namnrymd med `nosymfollow,nosuid,nodev,noexec` och avmonterar den efteråt.
  - Udev-regeln hindrar skrivbordet från att montera disken av sig själv (`UDISKS_AUTO=0`).
  - Har någon ändå monterat disken vägrar tjänsten. Mata ut den i filhanteraren och koppla in den igen.
- **Symlänkar på disken:** den som kan skriva på disken ska inte kunna styra vad root tar bort eller tar emot. Ligger en symlänk där tjänsten väntar sig en katalog eller en kopia avbryts körningen, och ingenting utanför disken rörs.
- **Ingår inte:** `/boot/efi` (GRUB och kernelbilden finns också i `/boot` i `@`), underliggande subvolymer (`/var/log`, `/var/cache`, `/var/lib/flatpak`, `/nix` och containrarna i `~/.local/share/containers`) och snapshots av `/` som lpkg och agenten tagit.
- **Agenten** ser bara tider, id:n och fel via `backup_status`. Felet från `btrfs send`/`receive` kan nämna en fil i `/home`. Det hamnar bara i journalen, och agenten får "the backup disk is full" eller en hänvisning till journalen. Den kan inte starta en kopia (`ai-*.service` är spärrade för `restart_service`).

**Återställa allt från disken**, till exempel till en ny disk från en live-USB med btrfs-layouten från bygglistan:

```bash
cryptsetup open /dev/sdX ai-backup && mount /dev/mapper/ai-backup /mnt/backup
mount /dev/<rot> /mnt/top                              # btrfs-volymens toppnivå
btrfs send /mnt/backup/legion/root/<id>/snapshot | btrfs receive /mnt/top
btrfs subvolume snapshot /mnt/top/snapshot /mnt/top/@  # skrivbar kopia blir /
btrfs subvolume delete /mnt/top/snapshot
for sv in var/log var/cache var/lib/flatpak nix; do    # nästlade subvolymer, se bygglistan fas 0
    rmdir /mnt/top/@/$sv && btrfs subvolume create /mnt/top/@/$sv
done
# samma för home → @home
```

Kopian av `/` har bara tomma kataloger där de nästlade subvolymerna satt, så de skapas på nytt. Loggarna och cachen är borta, och Flatpak-programmen installeras om från Flathub: namnen står i `~/.var/app`, som kom med i kopian av `/home`. Har du Nix: `sudo /usr/libexec/ai-nix-setup` fyller den tomma `/nix` igen, se [containrar.md](containrar.md#nix).

Lägg sedan in GRUB och `/boot/efi` igen (bygglistan fas 2).

```bash
ai-backup                       # status
sudo ai-backup enroll           # registrera den inkopplade disken
sudo ai-backup run              # kopiera nu, om disken sitter i
sudo ai-backup snapshot-home    # en snapshot av /home nu
systemctl list-timers 'ai-*'
```

## Diskhälsa

SSD:er brukar säga till innan de går sönder: NVMe-diskar räknar hur mycket av den utlovade livslängden som är förbrukad (`percentage_used`), hur många reservblock som finns kvar och hur många läsfel som har inträffat, och de sätter en kritisk varning när något är allvarligt. SATA-diskar räknar omallokerade och väntande sektorer.

`ai-disk-health.timer` kör `ai-disk-health` en gång om dagen och en kvart efter start. Det kör `smartctl -j -i -H -A` (smartmontools, bygglistan fas 6) på varje NVMe-disk och på SATA-diskar som varken är löstagbara eller sitter på USB. Sammanfattningen hamnar i `/var/cache/ai-disk-health/report.json`, som hälsokollen och `disk_health` i `hardware`-servern läser. Sedan körs hälsokollen.

Att läsa SMART kräver root (ett administrationskommando till NVMe-disken, eller ATA-kommandon genom SG_IO), och det har agenten inte. Tjänsten kör därför som root men får bara det den behöver: diskarnas enhetsfiler för läsning (`DeviceAllow=char-nvme r`, `block-sd r`), `CAP_SYS_ADMIN` och `CAP_SYS_RAWIO`, inget nätverk och en skrivskyddad rot utom sin cachekatalog. Serienummer och WWN sparas aldrig, bara modellen och hälsovärdena.

```bash
sudo ai-disk-health                     # läs diskarna nu och skriv en rad per disk
sudo systemctl start ai-disk-health     # läs, spara rapporten och kör hälsokollen
cat /var/cache/ai-disk-health/report.json
```

**btrfs** räknar själv fel per enhet: läs-, skriv- och flush-fel, och checksummor som inte stämmer (skadade data). Räknarna i `/sys/fs/btrfs/<uuid>/devinfo/<id>/error_stats` är läsbara för alla, så hälsokollen läser dem direkt. De växer tills någon nollställer dem med `sudo btrfs device stats -z /`. Ett checksummefel syns bara när datan läses, så `desktop-defaults` slår på `btrfs-scrub@-.timer`: en gång i månaden läser `btrfs scrub` allt på `/` med lägsta I/O-prioritet och jämför checksummorna. Då hittas skadade filer medan säkerhetskopian fortfarande har en hel version. Provat i en container: en fil som skadats direkt på disken gav `corruption_errs 2` och ett problem i hälsokollen.

```bash
systemctl list-timers 'btrfs-scrub*'
sudo btrfs scrub status /
sudo btrfs device stats /
```

Backupdisken på USB läses inte: en USB-brygga behöver egna flaggor till `smartctl` (`-d sat`), och disken sitter bara i då och då. Fråga agenten om den, så föreslår den kommandot.

## Batteriet

En laptop som mest sitter i laddaren håller längre om batteriet inte står på 100 % hela tiden. Legion 5 har Lenovos sparläge (conservation mode): laddningen stannar vid ungefär 80 %. Kärnan visar det på tre sätt, och `ai-battery-charge` klarar alla tre:

| I `/sys` | Datorer | Läget |
|---|---|---|
| `class/power_supply/BAT0/charge_types` | Lenovo med Linux 6.17 eller senare (`ideapad_laptop`), och andra | `Fast [Standard] Long_Life`, där hakparenteserna visar det valda. `Long_Life` är sparläget |
| `bus/platform/drivers/ideapad_acpi/*/conservation_mode` | Lenovo med äldre kärnor | `1` är sparläget på |
| `class/power_supply/BAT0/charge_control_end_threshold` | ThinkPad, ASUS, Framework med flera | Procenten laddningen stannar vid |

Kerneln har `CONFIG_IDEAPAD_LAPTOP=m`, så Legion får `charge_types`. Inställningen står i `/etc/battery-charge.conf`:

```ini
mode = long-life     # standard, long-life eller fast
limit = 80           # bara där datorn har charge_control_end_threshold
```

`battery-charge.service` skriver den till `/sys` vid start, och udev-regeln `90-battery-charge.rules` startar tjänsten igen när batteriet eller Lenovos drivrutin dyker upp (drivrutinen lägger till `charge_types` utan att säga till). Utan filen gör tjänsten ingenting. Ett felstavat värde är ett fel, inte "ingen gräns": tjänsten misslyckas, och hälsokollen visar det som en trasig tjänst. Lenovos firmware minns dessutom sparläget själv mellan omstarter.

Agenten får ändra filen med servern `changes`, så ändringen tar en snapshot först och går att ångra med `ai-changes undo`. Sedan startar den om `battery-charge.service` med `restart_service`. Tjänsten heter inte `ai-*` just för att agenten ska få starta om den. Be till exempel: "Batteriet sitter mest i laddaren, slå på sparläget."

Tjänsten försöker igen ett par gånger om laddreglagen inte finns än (de dyker upp en stund efter batteriet), men inte om filen är fel. Mer än fem starter på en minut nekar systemd, och då får agenten vänta en minut innan den startar om tjänsten igen. Den kan inte nollställa räknaren själv.

```bash
ai-battery-charge                          # vad batteriet klarar och inställningen
echo 'mode = long-life' | sudo tee /etc/battery-charge.conf
sudo systemctl restart battery-charge      # eller: sudo ai-battery-charge apply
```

Behöver du full laddning inför en resa skriver du `mode = standard` och startar om tjänsten. `fast` (snabbladdning) finns på nyare Lenovo-modeller och kan inte kombineras med sparläget.

## Verifierat mot goose 1.62.0

Provkört 2026-12-09 på laptopen (Pop!_OS): den officiella binären startades som en systemd-enhet genom `ai-goose-start`, med en låtsasmodell (OpenAI-kompatibel) som begär verktyget `system_state` och en ACP-klient över WebSocket. Sandlådan i `ai-goose.service` ingick inte i provet, se sist.

### Tillägget `developer`

- `enabled: false` i `config.yaml` **respekteras**. Utan `--with-builtin` är `developer` bara ett förval som konfigurationen kan stänga av. Modellen erbjöds inga skal- eller filverktyg.
- Ett namn i `[goose] builtins` (alltså `--with-builtin`) laddas **alltid**, även om `config.yaml` stänger av det. Lämna listan tom.
- goose slår också på andra inbyggda tillägg som förval: `analyze` (läser filer), `apps`, `Extension Manager` (låter modellen slå på tillägg, till exempel `developer`), `summon` (underagenter), `scheduler` och `tom`. De är nu avstängda i `system/goose/config.yaml`. Kvar blir systemd-verktygen och gooses eget `load_skill`.
- Sessioner som skapas via ACP laddar tilläggen från `config.yaml` (systemd-servern startade och svarade).
- **ACP-klienten är betrodd.** Enligt källkoden kan en klient skicka en egen tilläggslista i `session/new`, som då ersätter den i `config.yaml`, och byta läge för sessionen. Den som har `goose-secret` kan alltså slå på `developer`. Skyddet mot det är sandlådan och att hemligheten bara kan läsas av gruppen `ai-users`. Lägg därför bara till dig själv i gruppen. Varje program som körs som en medlem kan läsa filen och styra agenten, med de rättigheter sandlådan ger användaren `ai`.

### Godkännandelägen

| Läge | Vad som händer vid ett verktygsanrop |
|---|---|
| `auto` | Körs direkt, ingen fråga |
| `approve` | Klienten får `session/request_permission` för **varje** anrop, även verktyg märkta `readOnlyHint`. Nekas anropet får modellen veta det och anropet körs inte |
| `smart_approve` | Verktyg märkta `readOnlyHint` körs utan fråga. Övriga: modellen själv bedömer om anropet bara läser, annars frågas användaren (enligt källkoden, inte provkört) |
| `chat` | Utgånget. Tolkas som `approve`, verktygen finns kvar |

Regler i gooses `permission.yaml` (alltid tillåt, fråga, neka per verktyg) går före läget i `approve` och `smart_approve`.

Följd: tabellen över riskklasser ("Läsa: automatiskt") stämmer bara med `mode = "smart_approve"`. Med standardvärdet `approve` frågar goose även inför varje läsning. Att `smart_approve` låter modellen klassa omärkta verktyg spelar ingen roll så länge alla egna verktyg är märkta och skrivande verktyg ändå går via polkit.

### Loggning

- goose skickar **inte** vidare stderr från MCP-servrarna. Den läser in det i minnet och visar det bara om servern dör. Granskningsraderna syntes därför inte i journalen.
- Åtgärdat: `ai-mcp-systemd` skriver nu raderna direkt till journalen via `/dev/log` (och fortfarande till stderr). De hamnar under enheten: `journalctl -u ai-goose -t ai-mcp-systemd`.
- gooses egna loggar hamnar inte heller i journalen utan i `/var/lib/ai/.local/state/goose/logs/` (där ligger också `llm_request.*.jsonl` med hela modellanropen).

### Nätverksanrop utöver modellen

- **Modellkatalogen:** goose hämtar `https://models.dev/api.json` vid start. Det kommer från featuren `online-model-meta` (`goose::model_catalog::initialize()` i `crates/goose-cli/src/main.rs`). Receptet bygger med `portable-default`, som inte har den featuren, så anropet finns inte i vår binär.
- **Självuppdatering** (`goose update`, featuren `update`) finns inte heller i `portable-default`. Det är lpkg som äger `/usr/bin/goose`.
- **Telemetri** (PostHog) är opt-in. `ai-goose-start` sätter dessutom `GOOSE_TELEMETRY_OFF=1`, så att den är avstängd oavsett vad som står i gooses konfiguration.

### Sandlådan, systemenheten och bygget

Provat på laptopen under Pop!_OS, se [`provbygge.md`](provbygge.md):

- goose bygger och installeras via `lpkg`, även med rustc 1.97.1 (samma version som BLFS).
- `ai-goose.service` fungerar som riktig systemenhet: användaren `ai`, hemligheter via `LoadCredentialEncrypted`, läsrätt till journalen via `systemd-journal`, och granskningsraderna hamnar i `journalctl -u ai-goose`.

### Klienten `ai` mot goose

Provkört 2026-12-10 i en container. Där kördes goose 1.62.0 (`portable-default`) genom `ai-goose-start` med läget `approve`, den riktiga `ai-mcp-systemd` och låtsasmodellen från `tools/provning`, som begär `failed_units`:

- Med terminal: goose skickade `session/request_permission`, `ai` visade verktyget och frågade, svaret `y` gick fram och verktyget kördes. Det misslyckades bara för att containern saknar systemd.
- Utan terminal nekades anropet utan fråga, och modellen fick veta det.
- Fel hemlighet gav HTTP 401.
- Fake-servern i `agent/tests/test_acp_cli.py` efterliknar det här flödet.
- Med `packages` tillagd erbjöds modellen båda servrarnas verktyg (`packages__list_packages` med flera). I läget `smart_approve` kördes `list_packages` utan fråga och modellen fick paketlistan från en riktig lpkg-databas.

- **Snapshots, hela kedjan:** `ai` → goose → `ai-mcp-snapshot` → socket → hjälparen → en btrfs-volym på en loop-enhet, med samma upplägg som på laptopen. goose frågade, `ai` visade beskrivningen, och efter `y` fanns en skrivskyddad snapshot märkt `agent`. polkit-steget var här ersatt av en attrapp.
- **polkit på riktigt** (polkitd 124 med egen D-Bus i containern, via `tools/provning/prova-snapshot.sh`):
  - Regeln gav användaren `ai` ja och en annan användare nej, och nej för en annan åtgärd.
  - Hjälparen, som root med riktig `pkcheck`, skapade en snapshot åt en process som körde som `ai`, nekade den andra användaren och vägrade `delete`.

`goose serve` kräver att sessionens katalog (`/var/lib/ai`) finns. Annars svarar den `Invalid params: invalid directory path`.

### Den lokala modellen, provad i en container

Containern hade inget grafikkort, så det här säger inget om hastigheten eller om NVIDIA:s drivrutin fungerar (A10 i att-prova.md).

- `lpkg install shaderc` (3 min) och `lpkg install llama-cpp` (6 min) byggde från recepten. `glslc` blev en statisk binär.
- `ai-local fetch qwen3.5-2b` hämtade modellen och kontrollerade sha256.
- `ai-local devices` och `ai-local serve` valde Vulkan-enheten efter `[local] gpu`. Det var Mesas lavapipe, alltså Vulkan på processorn.
- `ai-goose-start` med `ai-local on` startade goose mot `llama-server` utan API-nyckel.
- `ai "How much memory does this computer have?"` gick hela vägen: goose anropade `hardware: memory and disk` och svarade rätt. Det tog 9 minuter med Vulkan i processorn.
- Med `llama-server` stoppad skrev `ai` felet och var man ska titta (`ai-local status`).

### Kvar att kontrollera på LFS-systemet

- Samma sak på LFS, med LFS egen systemd och en rustc byggd enligt BLFS.
- Att hemligheterna binds till TPM när systemd är byggt med tpm2-tss (`systemd-creds has-tpm2`).
- `ai-changes@.service` med sandlådan: att den kan skriva i `/etc`, ta snapshots och starta `systemd-run` för paketinstallationer.
- `ai-llm.service` med sandlådan: att NVIDIA:s Vulkan-drivrutin fungerar med `DevicePolicy=closed` och enhetslistan, och att kortet somnar (`cat /sys/bus/pci/devices/*/power/runtime_status`) när modellen har laddats ur.
- `ai-health.service` med sandlådan: att `systemctl` och `coredumpctl` fungerar utan nätverk.
- `ai-advisories.service` med sandlådan: att hämtningen når linuxfromscratch.org, och att `OnSuccess=` startar hälsokollen efteråt. Tolkningen är provad mot den riktiga sidan (2026-12-10): 161 meddelanden för 13.1, och en rättande version hittades i alla utom sex. En lpkg-databas med alla LFS 13.1-paket gav 20 träffar i 12 paket, bland annat expat (Critical), openssl, pcre2, util-linux och vim.
- Att COSMIC-sessionen startar `graphical-session.target`, så att `ai-health-notify` startar. Om `WAYLAND_DISPLAY` saknas i användarens systemd-miljö sätter notifieraren `wayland-0`.
