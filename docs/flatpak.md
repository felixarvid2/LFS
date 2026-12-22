# Flatpak – program från Flathub

Allt på systemet byggs från källkod, men vissa program finns inte som källkod eller går inte att bygga rimligt: Steam, Discord, Spotify, Zoom och liknande. De installeras som Flatpak från [Flathub](https://flathub.org). Varje program körs i en egen sandlåda med sina egna bibliotek (en *runtime*) och uppdateras för sig, utanför lpkg.

Flatpak finns inte i BLFS. Det byggs med lpkg tillsammans med lagringen under, libostree.

## Installera

Bygg först de här från BLFS och registrera dem med `lpkg adopt`:

- [GPGME](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gpgme.html), för Flathubs signaturer. GnuPG med libassuan, libksba och npth byggdes före Gcr i fas 6 steg 6, med `--disable-ldap` (BLFS listar OpenLDAP, som bara behövs för nyckelservrar via LDAP).
- [AppStream](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/appstream.html), med libxmlb, libfyaml och itstool enligt sidan. itstool kräver Python-modulen [lxml](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/python-modules.html#lxml), som bygger på libxml2 och libxslt från fas 3. Lägg till `-D man=false` i AppStreams `meson setup`: man-sidorna kräver docbook-xsl-ns, och bara docbook-xsl-nons är byggd.
- [xdg-dbus-proxy](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/xdg-dbus-proxy.html)

Bubblewrap, libseccomp, Polkit, Wayland, cURL, libarchive och libxml2 finns redan från fas 3 och 4. FUSE, JSON-GLib och gdk-pixbuf med glycin finns från fas 6 (steg 4 i [bygglistan](bygglista.md#fas-6--skrivbord-cosmic-på-wayland)). Sedan:

```bash
sudo lpkg install pyparsing libostree flatpak
```

pyparsing är ett Python-bibliotek som bara behövs när Flatpak byggs.

Efter installationen gäller följande:

- **Flathub är tillagt för hela systemet** genom `/usr/share/flatpak/remotes.d/flathub.flatpakrepo`. Filen kommer från receptet, så installationen behöver inget nät. Kontrollera med `flatpak remotes`.
- **`/var/lib/flatpak` är en egen btrfs-subvolym.** Program och runtimes tar flera GB. Därför hamnar de varken i snapshots av `/` eller i säkerhetskopian.
  - En återställning av `/` rör inte dina Flatpak-program: `ai-snapshot rollback` ger den nya roten en kopia av subvolymen som den är nu.
  - Gamla runtimes blir inte kvar i en månads snapshots.
  - Program installeras om från Flathub, så de behöver ingen säkerhetskopia. Dina inställningar i `~/.var/app` ligger i `/home` och kommer med.
- **Gruppen `wheel` installerar utan lösenord.** Flatpaks polkit-regel låter medlemmar installera och uppdatera program från signerade källor. Andra användare får frågan om lösenord.

## Använda

```bash
flatpak install flathub com.valvesoftware.Steam
flatpak run com.valvesoftware.Steam    # eller från startprogrammet
flatpak update                         # uppdatera alla program och runtimes
flatpak list --app
flatpak uninstall --unused             # ta bort runtimes som inget program använder
```

Programmen syns i COSMIC:s startprogram efter nästa inloggning. Flatpaks miljögenerator lägger till `/var/lib/flatpak/exports/share` i `XDG_DATA_DIRS`.

Installera program för hela systemet, alltså inte med `--user`. Program i `~/.local/share/flatpak` hamnar i varje snapshot av `/home` och i säkerhetskopian, och agenten ser dem inte.

## Programbutiken

![Utforska: veckans val överst och kort för program som är på väg upp](bilder/ai-store.png)

*Bygge i en weston-kompositor utan skärm, med Flathubs riktiga katalog. Inte laptopen.*

`ai-store` är den grafiska butiken (*Programbutik* i menyn, eller *App Store* på engelska) och ersätter COSMIC Store. Den byggs med lpkg (`recipes/ai-store`) och installeras av `tools/cosmic/install-all.sh` när Flatpak finns.

| Sida | Visar |
|---|---|
| Utforska | Veckans val, det som är på väg upp, populärt, nytt och alla avdelningar |
| Avdelningarna | Skapa, Arbeta, Lyssna och titta, Spela, Internet, Utveckla, Lära och Verktyg, med underkategorier och sortering |
| Appletar | Småprogram till COSMIC-panelen. De finns i System76:s egen källa (`apt.pop-os.org/cosmic`), som butiken lägger till först när du säger ja |
| Ett program | Bilder, beskrivning, nyheter, tillägg, hur mycket som ska hämtas och *Vad det kommer åt* |
| Installerade | Dina program, vad de tar på disken, och delar som inget program längre behöver |
| Uppdateringar | Det som väntar, ett i taget eller allt. Systemet självt uppdateras med `lpkg` |

- **Vad det kommer åt** är Flatpaks behörigheter i klartext, till exempel "Alla dina filer" eller "Kamera, USB-enheter och handkontroller". *Fråga agenten* öppnar en terminal med `ai -i` och en fråga om programmet.
- **Storleken** är den som Flatpak räknar fram för just din dator, med de runtimes som saknas.
- **Avinstallera** behåller programmets filer i `~/.var/app` om du inte kryssar i att de också ska bort.
- **Lösenord:** butiken kör som du. Är du med i `wheel` installerar Flatpaks polkit-regel utan att fråga.
- **Nätet:** katalogen och bilderna hämtas från Flathub, och topplistorna en gång om dagen. Butiken frågar aldrig Flathubs webbplats om ett enskilt program, men bilderna på en programsida hämtas när du öppnar den. De sparas i `~/.cache/ai-store` och städas efter en månad.
- **NVIDIA-kortet får sova:** butiken ritas av processorn.
- **Filer och länkar:** `.flatpakref`, `.flatpakrepo` och `appstream:`-länkar öppnas i butiken, som frågar innan något från en ny källa installeras. `ai-store updates`, `ai-store play` och `ai-store org.gimp.GIMP` öppnar en viss sida. Ctrl+F går till sökfältet.
- **Finns i COSMIC Store men inte här:** placera en applet på panelen direkt efter installationen (gör det i COSMIC:s inställningar), installation av videokodekar genom PackageKit, och spärren som hindrar datorn från att somna under en installation. Receptet `cosmic-store` finns kvar för den som vill ha båda: `lpkg install cosmic-store`.

## NVIDIA

Program i sandlådan når inte systemets NVIDIA-bibliotek. De får i stället drivrutinens användardel från Flathub, som runtimen `org.freedesktop.Platform.GL.nvidia-620-73-04` (för drivrutinen 620.73.04).

- **Versionen måste stämma exakt** med kernelmodulen som är laddad. `flatpak update` och `flatpak install` hämtar rätt version själva.
- **Efter en uppgradering av drivrutinen** (`lpkg upgrade nvidia-open nvidia-utils`) saknas den nya versionen tills du kör `flatpak update`. Fram till dess kan Flatpak-programmen inte använda NVIDIA-kortet. Hälsokollen varnar ("Flatpak programs cannot use the NVIDIA card").
- **Handkontroller i Steam** (Steam Input: DualSense, Switch Pro, 8BitDo, Steam Controller …) kräver Valves udev-regler på själva systemet: `lpkg install steam-devices`. De ger dig som är inloggad tillgång till kontrollernas hidraw-enheter och till `/dev/uinput`. Det senare betyder att Steam, och andra Flatpak-program med `--device=all`, kan skicka tangenttryckningar till hela skrivbordet. Installera det därför bara om du spelar med handkontroll i Steam. Agentens användare har ingen session och får ingenting av det.
- **32-bitarsprogram** som Steam behöver också `GL32.nvidia-…`. Den kommer med automatiskt när Steam installeras.
- **Köra på NVIDIA-kortet:** "Kör på diskret grafikkort" i COSMIC, eller `prime-run flatpak run …`. Miljövariablerna följer med in i sandlådan. I Steam kan du också sätta startalternativet `prime-run %command%` per spel.

Flathub hade 2026-12-11 tilläggen för både 620.73.04 (receptets version) och 620.85.02.

## Agenten

- **`flatpak_apps`** (servern `packages`) visar programmen och runtimes som är installerade för hela systemet. Den visar också om NVIDIA-tillägget stämmer med drivrutinen, och vilka uppdateringar som väntar.
- **Uppdateringar:** `ai-flatpak-updates.timer` frågar Flathub en gång om dagen, som användaren `ai` och utan root (`flatpak remote-ls --updates`). Resultatet hamnar i `/var/cache/ai-flatpak/updates.json`. Hälsokollen visar ett info-fynd, till exempel "2 Flatpak updates", och du installerar dem med `flatpak update` eller i [Programbutiken](#programbutiken). `ai-flatpak-updates` kör kollen direkt.
- **Läser bara.** Verktyget läser `/var/lib/flatpak` och resultatet av den dagliga kollen direkt, utan nät och utan kommandot `flatpak`.
- **Kan inte installera eller uppdatera** något. Agenten har inget skrivande verktyg för Flatpak, och användaren `ai` är inte med i `wheel`.
