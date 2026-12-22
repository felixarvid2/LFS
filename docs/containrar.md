# Andra distributioners paket: distrobox och Nix

lpkg bygger systemet från källkod, och Flatpak ger färdiga skrivbordsprogram ([flatpak.md](flatpak.md)). Två verktyg ger tillgång till resten utan att röra systemet:

- **distrobox:** en annan distribution i en container, med dess pakethanterare. `apt install`, `dnf install` eller `pacman -S` inne i lådan ger program som körs som om de vore installerade här. Lådan delar hemkatalogen, Wayland, ljudet, USB och grafikkortet med systemet.
- **Nix:** pakethanteraren från NixOS, med de över 100 000 paketen i nixpkgs. Varje användare installerar själv, utan root, och kan prova ett program utan att installera det.

| Du vill … | Använd |
|---|---|
| ha ett skrivbordsprogram som Steam, Discord eller Spotify | Flatpak |
| ha ett kommandoradsverktyg som inte har något recept | `nix profile add nixpkgs#verktyg` |
| prova något en gång | `nix shell nixpkgs#verktyg` eller `nix run nixpkgs#verktyg` |
| följa en guide som skriver `apt install` eller `dnf install`, eller använda ett program som bara finns som `.deb` eller `.rpm` | distrobox |
| ha en utvecklingsmiljö med en annan glibc eller en annan kompilator | distrobox, eller en `nix develop`-miljö |
| ändra själva systemet: kärnan, drivrutiner eller tjänster | lpkg, med ett recept |

Varken distrobox eller Nix ändrar något under `/usr` eller `/etc`. lpkg äger systemet, och agentens paketverktyg ser bara lpkg:s paket.

## Installera

Fas 6, steg 13 i [bygglistan](bygglista.md). Från BLFS behövs [Abseil-cpp](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/abseil-cpp.html) och [Protobuf](https://www.linuxfromscratch.org/blfs/view/stable-systemd/general/protobuf.html) (för netavark). GLib, json-c, libseccomp, nftables och Rustc finns redan, och SQLite kommer med LFS.

```bash
sudo lpkg install go conmon crun passt catatonit netavark podman distrobox
sudo lpkg install nix
```

Logga sedan ut och in igen. Då läser skalet `/etc/profile.d/nix.sh`, och `systemd-tmpfiles --user` gör containerlagringen till en subvolym (se nedan).

Go behövs bara för att bygga podman. Det tar några minuter, och podman ett par till.

## distrobox

```bash
distrobox create --name ubuntu --image docker.io/library/ubuntu:24.04
distrobox enter ubuntu                  # ett skal i lådan, med din användare och din hemkatalog
sudo apt install htop                   # i lådan: sudo utan lösenord gäller bara lådan
distrobox-export --app gimp             # i lådan: lägger programmet i COSMIC:s startprogram
distrobox list
distrobox rm ubuntu                     # hemkatalogen rörs inte
```

- **Avbilder:** `distrobox create -C` visar färdiga avbilder. Fedora: `registry.fedoraproject.org/fedora-toolbox:43`, Arch: `docker.io/library/archlinux:latest`. Ett namn utan register (`fedora:43`) letas upp på Docker Hub, se `/etc/containers/registries.conf`.
- **NVIDIA:** `distrobox create --nvidia …` delar värdens NVIDIA-bibliotek med lådan, så att CUDA och Vulkan på RTX 5060 fungerar där. Lådans egna NVIDIA-paket ska inte installeras.
- **Hemkatalogen är gemensam.** Det som lådan skriver i `~` (inställningar i `~/.config`, `~/.bashrc`) syns också utanför. Vill du skilja dem åt: `distrobox create --home ~/lådor/ubuntu …`.
- **Lådan är ingen säkerhetsgräns.** Den kör som du, med din hemkatalog och din session, så ett program i lådan kan göra allt som du kan. Den skyddar systemet från lådans pakethanterare, inte dig från programmen.
- **`distrobox-host-exec`** kör ett kommando på värden inifrån lådan. Första gången hämtar den hjälpprogrammet `host-spawn` från GitHub.

### Podman under

distrobox använder podman, och podman går att använda direkt: `podman run --rm -it docker.io/library/alpine sh`, eller quadlet-filer i `~/.config/containers/systemd/` för containrar som tjänster.

- **Utan root.** Varje användare har ett eget intervall på 65 536 id:n i `/etc/subuid` och `/etc/subgid`, som root i containern mappas till. `ai-subids` gav de användare som fanns när podman installerades ett intervall, och `useradd` ger nya användare ett (även installationens). Saknas din rad: `sudo /usr/libexec/ai-subids`.
- **Nätet** går genom pasta, utan root, brygga eller regler i brandväggen. distrobox använder värdens nät direkt. netavark behövs bara för podman-nätverk med root, och podman startar inte utan den.
- **Med root** (`sudo podman`) startar containrar, men de når inte nätet: brandväggens `forward`-kedja släpper allt ([brandvagg.md](brandvagg.md#regeluppsättningen)). Kör utan root, eller med `--network host`. `systemctl reload nftables` tömmer också netavarks regler. `sudo podman network reload --all` lägger tillbaka dem för containrar som kör. Kerneln behöver NAT-modulerna i `ai-native.config` (sedan 2026-12-22), annars stannar `sudo podman run` med ett nft-fel.
- **Lagringen:** avbilder och containrar ligger i `~/.local/share/containers`, ofta flera GB per låda. Den är en egen btrfs-subvolym (`/usr/share/user-tmpfiles.d/ai-containers.conf`, som `systemd-tmpfiles-setup.service` läser när du loggar in; podman-receptet slår på den för alla användare). Därför ingår den varken i snapshots av `/home` eller i säkerhetskopian ([agent.md](agent.md#säkerhetskopior)). Lådorna går att göra om: det som är värt att spara ligger i hemkatalogen. Fanns katalogen innan podman installerades förblir den en vanlig katalog. Flytta undan den och logga in igen för att få subvolymen.
- **Utrymme:** `podman system df` visar vad som används, och `podman image prune` tar bort avbilder som ingen låda använder.

## Nix

```bash
nix shell nixpkgs#cowsay -c cowsay hej      # prova utan att installera
nix profile add nixpkgs#ripgrep             # installera för dig: ~/.nix-profile/bin
nix profile list
nix profile upgrade --all
nix profile remove ripgrep
nix-collect-garbage --delete-older-than 30d # frigör plats från gamla versioner
```

`nix-command` och flakes är påslagna i `/etc/nix/nix.conf`, så `nix profile`, `nix shell`, `nix run` och `nix develop` fungerar direkt. `nixpkgs#…` betyder den senaste nixpkgs från GitHub, och Nix laddar ner färdiga paket från `cache.nixos.org`.

- **Flera användare.** `nix-daemon` (startas av `nix-daemon.socket`) gör alla ändringar i `/nix/store`. Byggen körs i en sandlåda som någon av användarna `nixbld1`–`nixbld32`, aldrig som root eller som du. Bara root är `trusted-users`, eftersom en betrodd användare kan lägga till egna binärcacher och därmed göra allt som root kan.
- **`/nix` är en egen btrfs-subvolym**, som `/var/lib/flatpak`. Snapshots av `/` tar inte med den, och en återställning med `ai-snapshot rollback` behåller den som den är. Den ingår inte heller i säkerhetskopian. Efter en återställning från säkerhetskopian fyller `sudo /usr/libexec/ai-nix-setup` den tomma `/nix` med Nix igen. Dina profiler i `~/.local/state/nix/profiles` följer med i kopian av `/home`, men de pekar på paket som inte längre finns. Läs av `nix profile list`, ta bort `~/.local/state/nix/profiles/profile*` och lägg till programmen igen med `nix profile add`.
- **Utrymme:** `min-free = 2G` i `nix.conf` gör att Nix själv samlar skräp när det börjar bli trångt under ett bygge. `nix-collect-garbage -d` tar bort allt som ingen profil längre använder.
- **Uppgradera Nix** med lpkg (`lpkg upstream nix` visar nya versioner), inte med `nix upgrade-nix`. Receptet lägger den nya versionens sökvägar i storen och gör en ny generation av standardprofilen. Sedan startar den om daemonen.
- **Ta bort Nix:** `sudo lpkg remove nix` tar bort paketet men inte `/nix`. Stoppa sedan `nix-daemon.socket` och `nix-daemon.service` och ta bort subvolymen med `sudo btrfs subvolume delete /nix`.

## Agenten

Agenten har inga egna verktyg för distrobox eller Nix. Den kan förklara och föreslå kommandon, men installerar inget i dina lådor eller profiler: de är dina, och agenten kör aldrig som du.

## Provat

Alla recept är byggda med lpkg i en container (Ubuntu 24.04, cgroup v1 med cgroup2 monterat för provet). Där fungerade podman med root, med netavarks brygga och catatonit som init, och podman utan root, med pasta och id-mappningen från `ai-subids`. distrobox fungerade också: `create`, `enter` (din användare, din hemkatalog, `sudo` i lådan), `stop` och `rm`. Nix installerades i en btrfs-rot (subvolymen `/nix`, 63 sökvägar, `nix-store --verify --check-contents`). En vanlig användare byggde en derivation i sandlådan genom daemonen. Uppgraderingen från 2.36.0 till 2.36.1 gav en ny generation av standardprofilen, och hela storen gick igenom kontrollen (2026-12-22). På laptopen återstår allt i [att-prova.md](att-prova.md#b10-distrobox-och-nix-containrarmd).
