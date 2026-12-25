# COSMIC – skrivbordet

[COSMIC](https://github.com/pop-os/cosmic-epoch) är System76:s skrivbordsmiljö för Wayland, skriven i Rust. Den består av drygt 30 separata repon:

- kompositorn `cosmic-comp`
- panelen, startprogrammet och inloggningsskärmen
- egna program som terminal, filhanterare och texteditor. I det här bygget går Stowfold, `ai-terminal` och Kladd före dem, se [Filhanteraren och terminalen](#filhanteraren-och-terminalen)

COSMIC finns inte i BLFS, så alla komponenterna byggs med lpkg. Biblioteken under kommer från BLFS, enligt [fas 6 i bygglistan](bygglista.md#fas-6--skrivbord-cosmic-på-wayland).

## Recepten

Repot [cosmic-epoch](https://github.com/pop-os/cosmic-epoch) samlar alla komponenter som git-submoduler. Varje submodul är låst till en exakt commit per release, till exempel taggen `epoch-1.12.0`. Recepten skapas därför ur cosmic-epoch i stället för att skrivas för hand:

```sh
tools/cosmic/gen-recipes.py epoch-1.12.0
```

Skriptet läser varje submoduls URL och commit och skriver `recipes/<komponent>/recipe.toml`. Varje recept har en [git-källa](lpkg.md#git-källor) låst till samma commit som cosmic-epoch. Skriptet skriver också metapaketet `recipes/cosmic-desktop`, som beror på alla komponenterna.

- **Ändra i generatorn, inte i recepten.** Byggsteg som skiljer sig från standarden (`just build-release --locked` följt av `just … install`) finns i tabellen `BUILD` i `gen-recipes.py`.
- `--locked` gör att Rust-beroendena tas exakt enligt `Cargo.lock` i varje repo.
- **Fem komponenter ingår inte i `cosmic-desktop`.** Deras recept skapas ändå.
  - `cosmic-store` ersätts av Programbutiken (`ai-store`, se [flatpak.md](flatpak.md#programbutiken)). `install-all.sh` bygger den när `flatpak` är installerat.
  - `cosmic-monitor` ersätts av Systempanelen (`ai-monitor`, se [agent.md](agent.md#systempanelen)).
  - `cosmic-launcher` ersätts av startprogrammet `ai-launcher` (se [agent.md](agent.md#startprogrammet)). De har samma filnamn och kan inte vara installerade samtidigt. `pop-launcher` används bara av `cosmic-launcher`.
  - `cosmic-initial-setup` är en välkomstguide för färdiga distributioner.
- `just` och `greetd` har egna, handskrivna recept. `just` byggs från crates.io. `greetd` byggs från git.sr.ht, låst till commiten för 0.10.3.

## Installera

```sh
sudo tools/cosmic/install-all.sh
sudo systemctl enable cosmic-greeter
```

`install-all.sh` bygger först `just` och `greetd`, sedan varje komponent och sedan `cosmic-desktop`. Sist bygger det AI-agentens panel-applet (`cosmic-applet-ai`, se [agent.md](agent.md#appleten-i-cosmic-panelen)), Systempanelen (`ai-monitor`, se [agent.md](agent.md#systempanelen)), Agentens logg (`ai-log`, se [agent.md](agent.md#agentens-logg)), AI-appen Loriner (`loriner`, se [agent.md](agent.md#loriner)), filhanteraren Stowfold, terminalen `ai-terminal`, Kladd, [skrivbordsprogrammen](#skrivbordsprogrammen) (`lfs-programs`), nätlabbet Nätlabb (`natlabb`, se [natlabb.md](natlabb.md)) och, om Flatpak finns, Programbutiken (`ai-store`). Systempanelen ersätter COSMIC Monitor, som därför inte ingår i `cosmic-desktop`. Receptet `cosmic-monitor` finns kvar för den som vill ha båda: `lpkg install cosmic-monitor`. `gen-recipes.py` lägger in appleten i `cosmic-panel`s standardpanel. Panelen hoppar över applets som inte är installerade. Paket som redan är installerade i rätt version hoppas över, så kör om skriptet om något bygge går fel.

Räkna med några timmar. Det är ungefär 25 Rust-byggen, och varje bygge hämtar sina crates från crates.io.

## Filhanteraren och terminalen

Två egna program med egna repon används i stället för COSMIC Files och COSMIC Terminal:

- **[Stowfold](https://github.com/felixarvid2/Linux-file-manager)** (`recipes/stowfold`): filhanterare med kolumner, delad vy, snabbtitt, etiketter, ångra och en karta över vad som tar plats. Ctrl+J frågar agenten om filerna du ser, se [agent.md](agent.md#filhanteraren). Ctrl+Shift+H visar tidigare versioner av en fil eller mapp ur ögonblicksbilderna av `/home`, se [agent.md](agent.md#tidigare-versioner-av-dina-filer). F1 visar kortkommandona.
- **[ai-terminal](https://github.com/felixarvid2/terminal)** (`recipes/ai-terminal`): terminal där agenten förklarar fel (Ctrl+Shift+E) och svarar på frågor (Ctrl+Shift+A). Den har delade rutor (Ctrl+Shift+D) och visar bilder, och Ctrl+Shift+P listar alla kommandon. Den använder samma agent som resten av systemet och kräver att du är med i `ai-users`.

| Var | Används | Ändras i |
|---|---|---|
| Mappar som öppnas från andra program | Stowfold | `cosmic-mimeapps.list` (`cosmic-session`) |
| Super+T, och förvalet i *Standardprogram* i inställningarna | `ai-terminal` | `system_actions` (`cosmic-settings-daemon`) och `cosmic-mimeapps.list` |
| Dockan för nya användare | Stowfold, `ai-terminal` och Programbutiken | `favorites` (`cosmic-applets`) |
| *Fråga agenten* och hälsokollens notiser | `ai-terminal` | `AI_TERMINAL` |
| F4 i Stowfold | `ai-terminal`, annars `cosmic-term` | `crates/core/src/apps.rs` i Stowfold |

`gen-recipes.py` lägger in de tre första. Det du själv väljer i COSMIC:s inställningar går före, och en docka du redan har ändrat ändras inte. Saknas något av programmen används COSMIC:s eget i stället, utom i dockan, som då visar en tom ikon. Det gäller Programbutiken tills Flatpak är installerat (fas 6 steg 12) och `install-all.sh` har körts igen.

**COSMIC:s egna ligger kvar bredvid:**

- `cosmic-files` ritar ikonerna på skrivbordet (`cosmic-files-applet`, som sessionen startar), så ta inte bort det. Det behövs också för att öppna `sftp://` och ansluta Android-telefoner, som Stowfold inte kan själv. När de väl är monterade ligger de under `/run/user/$UID/gvfs`, och då visar Stowfold dem.
- `cosmic-term` är reserven om `ai-terminal` inte skulle starta, till exempel efter ett fel i grafikdrivrutinen: `cosmic-term` i startprogrammet, eller en textkonsol med Ctrl+Alt+F3.

För att uppgradera något av dem ändrar du `version` och `commit` i receptet och kör `sudo lpkg install stowfold` eller `sudo lpkg install ai-terminal`.

**Stowfold hette Hylla före 0.4.0.** Har du Hylla installerad: kör `sudo lpkg upgrade`, `sudo lpkg install stowfold` och sedan `sudo lpkg remove hylla`. Inställningar, bokmärken och historik följer med första gången Stowfold startar. En docka du själv har ändrat, eller ett eget val i *Standardprogram*, pekar fortfarande på Hylla och får göras om.

## Skrivbordsprogrammen

Receptet `lfs-programs` bygger fem egna program ur [LFS-programs](https://github.com/felixarvid2/LFS-programs), skrivna i Rust med libcosmic som Programbutiken och Systempanelen:

| Program | Start | Ersätter |
|---|---|---|
| Skärmbild (`ai-screenshot`) | PrintScreen | `cosmic-screenshot` |
| Bildvisare (`ai-viewer`) | dubbelklick på en bild | `cosmic-viewer` som förval |
| Urklippshistorik (`ai-clipboard`) | Super+V | – |
| Musik (`ai-music`) | dubbelklick på en ljudfil | `cosmic-player` som förval för ljud. Film öppnas fortfarande där |
| Miniräknare (`ai-calc`) | en siffra eller `=` i startprogrammet | – (startprogrammets egen räknare tar vanliga tal, `ai-calc` enheter, valutor och procent) |

- **Text ur bilder** läses av `tesseract` med svenska och engelska. Det och `leptonica` finns inte i BLFS och har egna recept.
- **PrintScreen och mediatangenterna** sätts i receptet för `cosmic-settings-daemon` (tabellen `BUILD` i `gen-recipes.py`). Mediatangenterna använder `ai-music key …` i stället för `playerctl`, som inte finns här. Byggdes `cosmic-settings-daemon` före den ändringen tar `sudo lpkg upgrade` den.
- **Super+V** ligger i `/usr/share/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom`. COSMIC läser den tills du har lagt till en egen genväg. Har du redan egna: lägg till Super+V med kommandot `ai-clipboard` i Inställningar.
- **Standardprogrammen** står i `/etc/xdg/cosmic-mimeapps.list`. Ditt eget val i Inställningar går före.
- **Urklippshistoriken** fylls av användartjänsten `ai-clipboard.service`, som startar vid inloggningen.
- `cosmic-viewer` och `cosmic-screenshot` finns kvar. Vill du bara ha en bildvisare i menyn: `sudo lpkg remove cosmic-viewer`.

## Inloggning: greetd och cosmic-greeter

Inloggningen sköts av [greetd](https://git.sr.ht/~kennylevinsen/greetd), en liten inloggningsdemon, med `cosmic-greeter` som grafiskt gränssnitt. Receptet för `cosmic-greeter` installerar:

| Fil | Syfte |
|---|---|
| `/usr/lib/systemd/system/cosmic-greeter.service` | Startar greetd med `/etc/greetd/cosmic-greeter.toml`. Har `Alias=display-manager.service`, så `systemctl enable` gör den till inloggningshanterare |
| `/usr/lib/systemd/system/cosmic-greeter-daemon.service` | Hjälptjänst som läser användarnas inställningar (bakgrund, tema) åt inloggningsskärmen |
| `/etc/pam.d/cosmic-greeter` | PAM-filen, skriven för BLFS (`system-auth` med flera). Debians fil fungerar inte här |
| `/usr/lib/sysusers.d/cosmic-greeter.conf` | Systemanvändaren `cosmic-greeter`, skapas vid installationen |

Efter inloggningen startas `start-cosmic` från `/usr/share/wayland-sessions/cosmic.desktop`, och därefter `cosmic-session`.

Om inloggningsskärmen inte kommer upp kan du växla till en textkonsol med Ctrl+Alt+F2 och läsa `journalctl -b -u cosmic-greeter`. Stäng av den med `systemctl disable cosmic-greeter` för att boota till textläge igen.

## Polkit och agenten

COSMIC:s polkit-agent finns i `cosmic-osd`. Den visar lösenordsdialogen när ett program ber om behörighet via polkit. Agentens skrivande verktyg ger aldrig en sådan dialog: användaren `ai` har ingen session, och regeln säger ja eller nej direkt (se [agent.md](agent.md#mcp-servern-actions)).

## Grafikkort

`cosmic-comp` ritar på AMD-grafiken, som har skärmen. Program körs på NVIDIA-kortet i två fall:

- när du väljer **Kör på** följt av NVIDIA-kortets namn i appbiblioteket (Super+A), vilket kräver `switcheroo-control`
- när programmets `.desktop`-fil har `PrefersNonDefaultGPU=true`

Det gäller läget *Hybrid*. Du kan också stänga av NVIDIA-kortet eller låta det rita allt: *Systempanelen*, *Grafik*, eller `gpu-mode` ([Grafiklägen](nvidia-hybrid.md#grafiklägen)).

Se [nvidia-hybrid.md](nvidia-hybrid.md).

## Uppgradera

```sh
git ls-remote --tags https://github.com/pop-os/cosmic-epoch    # se nya epoch-taggar
tools/cosmic/gen-recipes.py epoch-1.13.0                        # skriver om recepten
git diff recipes/                                               # granska nya commits
sudo tools/cosmic/install-all.sh                                # bygger det som ändrats
```

lpkg håller en git-spegel per repo, så en uppgradering hämtar bara nya commits.

## Provbyggt

### I container

Alla 28 komponenter utom `cosmic-wallpapers` är byggda och installerade med lpkg i en tom rot, 2026-12-10, i en Ubuntu 24.04-container med 4 vCPU och rustc 1.97.0. Bibliotekens `-dev`-paket användes i stället för BLFS.

Byggberoendena i recepten kommer från vilka bibliotek varje program länkar mot direkt (`readelf -d`, `NEEDED`). Tre bibliotek öppnas i stället med `dlopen` när programmet körs: `libwayland-client`, `libEGL` och `libvulkan`. De ingår i fas 4.

| Komponent | Tid | Länkar mot (utöver glibc) |
|---|---|---|
| `just` 1.59.0 | 2 min | – |
| `greetd` 0.10.3 | 20 s | linux-pam |
| `cosmic-comp` | 10 min | libdisplay-info, gbm (Mesa), libinput, pixman, seatd, libudev, libxkbcommon |
| `cosmic-greeter` | 7 min | linux-pam, dav1d, libxkbcommon. Behöver också libclang för att bygga |
| `cosmic-session` | 1 min 19 s | – |
| `cosmic-applets` | 12 min 24 s | libdbus, libudev, libxkbcommon |
| `cosmic-settings` | 11 min 41 s | dav1d, libudev, libxkbcommon |
| `cosmic-files` | 12 min 1 s | GLib, libxkbcommon |
| `cosmic-edit` | 9 min 26 s | GLib, libxkbcommon |
| `cosmic-term` | 8 min 35 s | libxkbcommon |
| `cosmic-viewer` | 8 min 36 s | dav1d, libstdc++, libxkbcommon |
| `cosmic-player` | 6 min 50 s | GStreamer och gst-plugins-base, GLib, libxkbcommon |
| `xdg-desktop-portal-cosmic` | 8 min 55 s | PipeWire, gbm (Mesa), GLib, libxkbcommon |
| `cosmic-settings-daemon` | 5 min 19 s | PipeWire, libudev |
| `cosmic-app-library`, `cosmic-launcher`, `cosmic-monitor`, `cosmic-notifications`, `cosmic-osd`, `cosmic-panel` | 4–7 min var (`cosmic-panel` 3 min 53 s) | libxkbcommon |
| `cosmic-osk` | 5 min 13 s | libudev, libxkbcommon |
| `cosmic-workspaces-epoch` | 5 min 21 s | gbm (Mesa), libxkbcommon |
| `cosmic-bg` | 2 min 38 s | dav1d |
| `cosmic-idle`, `cosmic-randr`, `cosmic-screenshot`, `pop-launcher` | under 3 min var | – |
| `cosmic-icons`, `cosmic-sound-theme` | några sekunder | – (bara filer) |

Två komponenter misslyckades först. `cosmic-player` saknade GStreamer och `cosmic-settings-daemon` saknade PipeWire. Båda står nu som byggberoenden. Det sammanlagda bygget tog drygt 2,5 timmar med 4 vCPU.

### På laptopen

Se [`att-prova.md`](att-prova.md), punkt A7. `just`, `cosmic-comp` och `cosmic-greeter` är byggda med lpkg under Pop!_OS, och `cosmic-wallpapers` är hämtade via git-LFS från GitHub. Inget av det är startat än, och hela skrivbordet är inte provat.
