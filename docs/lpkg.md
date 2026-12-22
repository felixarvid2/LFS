# lpkg – pakethanteraren

LFS saknar pakethanterare, och en AI-agent som ska kunna "hantera program" behöver en. `lpkg` är en liten pakethanterare för källkod. Den är skriven i Python med bara standardbiblioteket, så den fungerar direkt efter LFS kapitel 8.

- **Bygga:** källkoden laddas ner och kontrolleras med sha256. Receptets skript körs, och allt installeras med `DESTDIR=$PKG` till en staging-katalog som packas till `<namn>-<version>.tar.xz`.
- **Installera:** arkivet packas upp i `/`, och varje fil registreras med sha256 i SQLite (`/var/lib/lpkg/db.sqlite`).
- **Uppgradera:** filer som inte längre finns i den nya versionen tas bort. **Konfigurationsfiler i `/etc` som du har ändrat behålls**, och den nya versionen sparas som `*.lpkg-new`.
  - Varje fil skrivs först under ett tillfälligt namn i samma katalog och byts sedan in med `rename`. Ett program som har den gamla versionen öppen, till exempel `sshd` med `libcrypto.so` under en OpenSSL-uppdatering, behåller den. Om filen i stället skrevs över på plats skulle programmet krascha (SIGBUS). Ingen fil är heller halvskriven eller saknas en stund.
- **Ägare:** allt i ett paket ägs av root. En setgid-fil skulle då bli setgid root, så lpkg tar bort setgid-biten och skriver det i loggen. Receptet ger filen rätt grupp i `post_install`, som `util-linux` gör för `wall` och `write`.
- **Säkerhet:**
  - Arkiv med `..`-sökvägar avvisas, liksom arkiv som skriver genom en symlänk.
  - Filer som ägs av ett annat paket skrivs inte över, om du inte anger `--force`.
  - Utan sha256 i receptet vägrar `lpkg` bygga.

## Kommandon

```bash
lpkg fetch <recept>            # ladda ner och kontrollera källkoden
lpkg build <recept>            # bygg arkivet (kan köras som vanlig användare)
lpkg install <recept|arkiv>    # bygg om det behövs och installera (som root)
lpkg remove <namn>             # vägrar om ett annat paket beror på det
lpkg adopt <namn> <version>    # registrera något du byggt för hand enligt LFS/BLFS
lpkg list | info <namn> | files <namn> | owner <sökväg>
lpkg needs-rebuild             # t.ex. nvidia-open efter en ny kernel
lpkg upgrade [namn …]          # alla installerade paket med nyare recept, se nedan
lpkg upgrade --dry-run         # visa bara vad som skulle göras
lpkg upstream [namn …]         # recepten mot de senaste uppströmsversionerna, se nedan
lpkg clean [--dry-run]         # rensa gamla paketarkiv och oanvända källor ur cachen, se nedan
lpkg --json list               # maskinläsbart, för skript
lpkg install --no-snapshot …   # utan snapshot först, se nedan
```

Miljövariabler:

| Variabel | Standardvärde |
|---|---|
| `LPKG_RECIPES` | recepten bredvid `lpkg.py` i repot (`/usr/src/ai-native-lfs/recipes`). Därför fungerar `sudo lpkg …`, fast sudo tar bort variabeln |
| `LPKG_CACHE` | `/var/cache/lpkg` |
| `LPKG_ROOT` | `/` |
| `LPKG_DB` | `$LPKG_ROOT/var/lib/lpkg/db.sqlite` |

`MAKEFLAGS` respekteras. Annars används `-j<antal kärnor>`.

### Uppgradera

`lpkg upgrade` jämför varje installerat paket med receptet. Handbyggda (`adopted`) paket räknas också. Paket med en nyare version i receptet byggs och installeras. Versioner jämförs på siffrorna, så 2.42.4 är nyare än 2.42 och 10.49 är nyare än 10.9.

Ändras ett recept men inte källkoden får versionen en egen siffra sist, till exempel `1.12.0-2`. Utan den ser `lpkg upgrade` och `install-all.sh` ingen skillnad och bygger inte om paketet. `lpkg upstream` räknar `1.12.0-2` som uppströms 1.12.0. COSMIC:s recept får siffran ur tabellen `RELEASE` i `gen-recipes.py`, och de egna programmen i `agent/` höjer versionen i `Cargo.toml` och receptet.

- Paket som är byggda mot ett av dem (`rebuild_with`, till exempel `nvidia-open` mot `linux`) byggs om efteråt, med samma version.
- Ordningen följer beroendena: det som ett paket byggs mot eller kör med installeras först. Varje paket byggs mot det som just installerades.
- lpkg tar en snapshot före den första ändringen. Om ett bygge misslyckas på vägen stannar lpkg där, säger vilka paket som redan bytts ut, och snapshoten tar tillbaka alla.
- Med namn uppgraderas bara de paketen (och de som byggs om mot dem).
- Sist, på det riktiga systemet, kör lpkg `ai-restarts`. Det visar vilka program som fortfarande kör de gamla filerna och hur de startas om, se [agent.md](agent.md#omstarter-efter-uppdateringar).

```
$ sudo lpkg upgrade
lpkg: upgrading:
zlib                 1.3.1 → 1.4
openssl              4.0.1 → 4.1.1
…
upgraded 11 packages
sshd.service: sshd uses /usr/lib/libcrypto.so.4
    → sudo systemctl restart sshd.service
```

### Uppströmsversioner

`lpkg upstream` jämför varje recept med de senaste versionerna uppströms. Förhandsversioner (rc, beta, alpha, dev) räknas inte. Var lpkg tittar avgörs av receptets första källa:

| Källa | Hur |
|---|---|
| git-källa, eller en tarboll från GitHub, GitLab eller sourcehut | förrådets taggar (`git ls-remote --tags`). `v1.2.3`, `openssl-4.1.1`, `epoch-1.12.0` och `R_2_11_0` läses som versioner |
| `static.crates.io` | crates.io:s lista över versioner |
| annan tarboll | katalogen den ligger i, till exempel `https://zlib.net/fossils/`, och filerna `namn-1.2.3.tar.*` där |

Räcker inte det skriver receptet var lpkg ska titta:

```toml
[upstream]
git = "https://github.com/util-linux/util-linux"   # i stället för nedladdningskatalogen
tag = '^b(\d+)$'                                    # llama.cpp: taggarna b13151 …
ignore = '^1\.\d*[13579]\.'                        # d-bus: udda mindre versioner är utvecklingsversioner
index = "https://download.nvidia.com/XFree86/Linux-x86_64/"
file = '(\d+\.\d+(?:\.\d+)?)'                     # namnen i index, med versionen som grupp
none = true                                        # steam-devices: inga versioner uppströms, räknas som lokalt
```

Så här såg det ut i containern 2026-12-10:

```
$ lpkg upstream
d-bus                        1.16.4         1.16.6         newer
goose                        1.62.0         1.63.0         newer  (in its series: 1.62.0)
kladd                        2.21.0         2.21.1         newer
libffi                       3.8.2          3.8.3          newer
llama-cpp                    b13151         13156          newer
nvidia-open                  620.73.04      620.85.02      newer  (in its series: 620.73.04)
nvidia-utils                 620.73.04      620.85.02      newer  (in its series: 620.73.04)
openssl                      4.1.0          4.1.1          newer
vim                          9.2.1434       9.2.1514       newer
9 of 58 recipes have a newer upstream release
```

Efter den körningen har openssl (4.1.1), d-bus (1.16.6) och kladd (2.21.1) uppdaterats, se nedan.

*In its series* är den senaste versionen med samma två första siffror, till exempel en ny 7.3.x-kernel. Uppströms nvidia-katalog listar också betaversioner: kontrollera på <https://www.nvidia.com/en-us/drivers/unix/> innan du byter. `--all` visar också recepten som är aktuella, och `--json` ger allt maskinläsbart. Recept som byggs ur repot självt (`cosmic-applet-ai`) får läget `local`.

`ai-upstream.timer` kör kontrollen en gång i veckan som användaren `ai`. Hälsokollen visar resultatet som info, och agenten läser det med `upstream_versions`. En nyare version uppströms går inte att installera förrän receptet uppdaterats: `git pull` i `/usr/src/ai-native-lfs`, eller ändra receptet själv (version, `sha256` eller `commit`), och sedan `sudo lpkg upgrade`.

### Rensa cachen

Cachen i `/var/cache/lpkg` växer med varje ny version: källkoden i `sources/` och de byggda arkiven i `packages/`. Kerneln tar med sitt byggträd för `nvidia-open`, och COSMIC:s git-speglar är stora, så det blir många GB efter några uppgraderingar.

```bash
sudo lpkg clean --dry-run      # visa vad som skulle tas bort och hur mycket det är
sudo lpkg clean
```

| Tas bort | Sparas |
|---|---|
| Paketarkiv av versioner som inte är installerade | Arkivet för den installerade versionen, så att den går att installera om utan att byggas, och arkivet för receptets version |
| Nedladdningar och git-speglar som inget recept använder längre | Det som recepten använder nu |
| Avbrutna nedladdningar (`*.part`) | git-lfs-objekten i `sources/lfs/` |

lpkg vägrar om något recept inte går att läsa, eftersom dess källor annars skulle se oanvända ut. `/var/cache` är en egen subvolym ([bygglistan](bygglista.md#fas-0--förberedelser)), så snapshots av `/` håller inte kvar det som tas bort, och en rollback tar inte tillbaka cachen. Efter en rollback till en snapshot kan arkivet för en äldre version därför vara borta. Då byggs den om från receptet i stället.

### Snapshot före ändringar

Innan `lpkg install`, `lpkg upgrade` eller `lpkg remove` ändrar `/` tar lpkg en btrfs-snapshot med `ai-snapshot create --by lpkg`:

```
lpkg: snapshot 20261210-140512 taken; undo with: ai-snapshot rollback 20261210-140512
```

Bygget görs först, så snapshoten tas precis före installationen. Snapshoten märks `lpkg` i `ai-snapshot list`. lpkg:s 20 senaste sparas och äldre tas bort, medan dina och agentens snapshots aldrig rörs. Se [agent.md](agent.md#snapshots) för återställning.

| Läge | Vad som händer |
|---|---|
| `--root` är inte `/` (provbyggen, tomma rötter) | Ingen snapshot |
| `--no-snapshot` eller `LPKG_SNAPSHOT=0` | Ingen snapshot |
| `ai-snapshot` finns inte (före fas 5 i bygglistan) | Ingen snapshot, en rad i loggen |
| `ai-snapshot check` säger att `/` inte har btrfs-uppsättningen | Ingen snapshot, en rad i loggen |
| Uppsättningen är rätt men snapshoten misslyckas | **Installationen avbryts.** Kör om med `--no-snapshot` om du vill fortsätta ändå |

Skript som installerar många paket tar en enda snapshot först och sätter sedan `LPKG_SNAPSHOT=0`, som `tools/cosmic/install-all.sh` gör.

## Receptformat (`recipes/<namn>/recipe.toml`)

```toml
[package]
name = "exempel"
version = "1.2.3"
description = "Kort beskrivning"

[[source]]                       # en eller flera
url = "https://example.org/exempel-{version}.tar.xz"
sha256 = "…"                     # krävs
# filename = "…"                 # om URL:en inte slutar med filnamnet
# extract = false                # t.ex. patchar och .run-filer

[depends]
build = ["meson", "ninja"]       # varnar om de saknas
run = ["glib"]                   # krävs vid installation
rebuild_with = ["linux"]         # "needs-rebuild" när linux byter version

[build]
script = '''
meson setup build --prefix=/usr --buildtype=release
ninja -C build
DESTDIR="$PKG" ninja -C build install
'''

[hooks]                          # körs som root vid install/remove
post_install = '''systemctl --root="$LPKG_ROOT" enable exempel.service'''
pre_remove = '''systemctl --root="$LPKG_ROOT" disable exempel.service'''
```

### Git-källor

Program som saknar release-tarballs, som COSMIC och greetd, hämtas med git i stället:

```toml
[[source]]
git = "https://github.com/pop-os/cosmic-comp"
commit = "0681eaf68324d2afd8cac175d1e10a22b7d34cdf"   # krävs, hela 40-teckens-hashen
# filename = "…"                 # katalognamnet under $SRC, förval är repots namn
# submodules = true              # checka ut git-submoduler
# lfs = true                     # hämta git-LFS-filer (t.ex. bilder)
```

- **Commit i stället för kontrollsumma.** En commit-hash pekar ut exakt ett innehåll, på samma sätt som `sha256` för en tarball. Taggar och grenar godtas inte, eftersom de kan flyttas.
- lpkg håller en spegel (`git clone --bare`) per repo i `$SOURCES/git/`. Nästa version hämtar bara nya commits.
- Bygget får en egen utcheckning (`detached HEAD`) och lpkg kontrollerar att `HEAD` är den angivna commiten.
- **Git-LFS** behöver inte programmet `git-lfs`. lpkg läser LFS-pekarfilerna, hämtar objekten via LFS-serverns batch-API och kontrollerar storlek och `sha256` för varje fil innan den ersätter pekaren. Objekten cachas i `$SOURCES/lfs/`.

Skriptet körs med `bash -euo pipefail` i källkodens toppkatalog, och har tillgång till följande variabler:

| Variabel | Innehåll |
|---|---|
| `$PKG` | Staging-katalogen som allt installeras till |
| `$SRC` | Katalogen med uppackad källkod och de filer som inte packas upp, t.ex. patchar |
| `$SOURCES` | Nedladdningscachen |
| `$RECIPE_DIR` | Receptets katalog, för egna filer |
| `$NAME`, `$VERSION` | Paketets namn och version |
| `$MAKEFLAGS` | Parallellitet för bygget |

Installera alltid under `/usr`, aldrig via symlänkarna `/lib` eller `/bin`.

## Arbetsflöde för BLFS-paket

1. Läs BLFS-sidan.
2. Skriv ett recept: kopiera kommandona från boken och lägg till `DESTDIR="$PKG"` på installationsraden.
3. Kör `lpkg install <namn>`.

Paket som du hellre bygger direkt efter boken registrerar du med `lpkg adopt`.

## Säkerhetsuppdateringar av LFS-paket

LFS-paketen från kapitel 8 är registrerade med `lpkg adopt` och har ingen fillista. När LFS eller BLFS publicerar ett säkerhetsmeddelande för ett av dem syns det i [hälsokollen](agent.md#säkerhetsmeddelanden). Finns det ett recept med rättelsen står kommandot i fyndet:

```bash
cd /usr/src/ai-native-lfs && git pull      # nya recept
ai-advisories                              # vilka paket som berörs, och receptet som rättar
sudo lpkg upgrade                          # bygger, tar en snapshot och ersätter de handbyggda versionerna
```

`sudo lpkg install openssl` gör samma sak för ett enda paket.

- Recepten följer LFS utvecklingsbok (systemd), kapitel 8, med `DESTDIR="$PKG"`. Det är den bok säkerhetsmeddelandena hänvisar till. Shadow byggs som i BLFS, med Linux-PAM.
- Några recept låg före boken när de skrevs, eftersom uppströms släppt säkerhetsrättelser som boken inte tagit med. Alla är provbyggda med lpkg:
  - **OpenSSL 4.1.1** (1 december): bland annat en förbigång av ECH-kontrollen. Grad Moderate. Samma ABI, `libssl.so.4`. Signaturen är kontrollerad.
  - **libffi 3.8.3** (4 december): härdar closures och `ffi_prep_cif` mot 13 GitHub-advisories, bland annat att `ffi_closure_alloc` inte längre faller tillbaka på skrivbart och körbart minne. Samma ABI, `libffi.so.8`. libffi signerar inte sina utgåvor. I stället jämfördes tarbollen med git-taggen, och bara README och de omgenererade `config.guess`/`config.sub` skilde sig.
  - **PCRE2 10.50** (14 december): tolv GitHub-advisories. Samma ABI, `libpcre2-8.so.0`.
  - **D-Bus 1.16.6** (8 december): CVE-2026-143951. Förfalskade svar kunde förbigå polkit i systemtjänster som använder libdbus. Det är viktigt här, eftersom agentens rättigheter avgörs av polkit. Signaturen är kontrollerad. `dbus-daemon` byter version först vid nästa start.
- Efter `lpkg install` är paketet inte längre `adopted`. Det har en fillista, och nästa uppdatering tar bort filer som inte finns kvar. `lpkg adopt` vägrar därefter att registrera det som handbyggt igen, och `adopt-lfs.sh` hoppar över paket som redan finns.
- Filer som bara fanns i den handbyggda versionen ligger kvar, till exempel `/usr/lib/libz.so.1.3.2` eller `/usr/share/doc/openssl-4.0.1`. lpkg vet inte att de finns, och de stör inte.
- Dina konfigurationsfiler behålls: `/etc/ssl/openssl.cnf`, `/etc/login.defs` och `/etc/default/useradd`. De nya versionerna hamnar bredvid som `*.lpkg-new`.
- Program som redan kör fortsätter med den gamla versionen tills de startas om. `lpkg upgrade` visar efteråt vilka det är, och hälsokollen påminner om dem. `dbus-daemon` byter först vid nästa start.
- Agenten kan också installera uppdateringen (`install_package` i `changes`-servern), efter din fråga och polkit.

Recepten är provbyggda med lpkg i en container (Ubuntu 24.04, 2026-12-10). Alla elva installerades sedan över en testrot med de handbyggda LFS 13.1-paketen registrerade. Ett program som hade det gamla `libcrypto.so.4` laddat körde vidare under OpenSSL-uppdateringen. `wall` och d-bus hjälpprogram fick rätt grupp, och `/etc/ssl/private` behöll 0700. Efteråt gav säkerhetskollen bara Python-meddelandena. `xz` 5.8.5 (signaturen kontrollerad) och PCRE2 10.50 kom till 2026-12-22 och är provbyggda på samma sätt.

Recept finns för: `d-bus`, `expat`, `libffi`, `openssl`, `patch`, `pcre2`, `pkgconf`, `shadow`, `util-linux`, `vim`, `xz` och `zlib`. Python 3.14 → 3.15, som säkerhetsmeddelandena för Python föreslår, är ett större byte: alla Python-moduler måste byggas om för den nya versionen. Det görs därför inte med ett recept här. glibc rättas med en patch enligt boken.
