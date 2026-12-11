# Flatpak – program från Flathub

Allt på systemet byggs från källkod, men vissa program finns inte som källkod eller går inte att bygga rimligt: Steam, Discord, Spotify, Zoom och liknande. De installeras som Flatpak från [Flathub](https://flathub.org). Varje program körs i en egen sandlåda med sina egna bibliotek (en *runtime*) och uppdateras för sig, utanför lpkg.

Flatpak finns inte i BLFS. Det byggs med lpkg tillsammans med lagringen under, libostree.

## Installera

Bygg först de här från BLFS och registrera dem med `lpkg adopt`:

- [libassuan](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libassuan.html), [libksba](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/libksba.html), [npth](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/npth.html), [GnuPG](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gnupg.html) och [GPGME](https://www.linuxfromscratch.org/blfs/view/stable-systemd/postlfs/gpgme.html), för Flathubs signaturer. BLFS listar också OpenLDAP för GnuPG. Den behövs bara för nyckelservrar via LDAP: lägg till `--disable-ldap` i GnuPG:s `configure` i stället.
- [AppStream](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/appstream.html), med libxmlb, libfyaml och itstool enligt sidan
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

**COSMIC Store** (`cosmic-store`) är COSMIC:s grafiska butik för Flathub. Den byggs mot libflatpak och installeras av `tools/cosmic/install-all.sh` när Flatpak finns. Provbyggd med lpkg i en container mot receptens libostree och flatpak (2026-12-11).

Installera program för hela systemet, alltså inte med `--user`. Program i `~/.local/share/flatpak` hamnar i varje snapshot av `/home` och i säkerhetskopian, och agenten ser dem inte.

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
- **Uppdateringar:** `ai-flatpak-updates.timer` frågar Flathub en gång om dagen, som användaren `ai` och utan root (`flatpak remote-ls --updates`). Resultatet hamnar i `/var/cache/ai-flatpak/updates.json`. Hälsokollen visar ett info-fynd, till exempel "2 Flatpak updates", och du installerar dem med `flatpak update` eller i COSMIC Store. `ai-flatpak-updates` kör kollen direkt.
- **Läser bara.** Verktyget läser `/var/lib/flatpak` och resultatet av den dagliga kollen direkt, utan nät och utan kommandot `flatpak`.
- **Kan inte installera eller uppdatera** något. Agenten har inget skrivande verktyg för Flatpak, och användaren `ai` är inte med i `wheel`.
