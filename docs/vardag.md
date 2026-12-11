# Vardagen: vad datorn gör själv, och vad du gör

En översikt för när systemet är installerat. Detaljerna står i dokumenten som länkas.

## Det som sker av sig självt

| När | Vad | Enhet | Mer |
|---|---|---|---|
| Varje timme, och fem minuter efter start | Hälsokollen letar efter problem och säger till med en notis | `ai-health.timer` | [agent.md](agent.md#hälsokollen) |
| Varje timme | Skrivskyddad snapshot av `/home`. Sparas: en per timme ett dygn, en per dag en vecka och en per vecka en månad | `ai-home-snapshot.timer` | [agent.md](agent.md#säkerhetskopior) |
| När backupdisken kopplas in, och varje dag om den sitter i | Kopia av `/` och `/home` till disken med etiketten `ai-backup` | `ai-backup.service`, `ai-backup.timer` | [agent.md](agent.md#kopior-till-en-extern-disk) |
| Före varje `lpkg install`, `remove` och ändring av agenten | Snapshot av `/` | lpkg, `ai-snapshotd` | [agent.md](agent.md#snapshots) |
| Varje dag | LFS:s och BLFS:s säkerhetsmeddelanden jämförs med de installerade paketen | `ai-advisories.timer` | [agent.md](agent.md#säkerhetsmeddelanden) |
| Varje dag | Uppdateringar på Flathub | `ai-flatpak-updates.timer` | [flatpak.md](flatpak.md) |
| Varje dag, och en kvart efter start | Diskarnas SMART-värden | `ai-disk-health.timer` | [agent.md](agent.md#diskhälsa) |
| Varje vecka | Recepten jämförs med uppströms senaste versioner | `ai-upstream.timer` | [lpkg.md](lpkg.md) |
| Varje månad | `btrfs scrub` kontrollerar alla checksummor på `/` | `btrfs-scrub@-.timer` | [agent.md](agent.md#diskhälsa) |
| Hela tiden | zram-swap, och systemd-oomd som stänger ett program innan skrivbordet fryser | `zram-swap.service`, `systemd-oomd` | [minne.md](minne.md) |
| Hela tiden | Brandväggen släpper inte in något som datorn inte bett om | `nftables.service` | [brandvagg.md](brandvagg.md) |
| Vid start, och när batteriet dyker upp | Laddgränsen i `/etc/battery-charge.conf` | `battery-charge.service` | [agent.md](agent.md#batteriet) |

Alla tider:

```bash
systemctl list-timers
```

Hälsokollen samlar det som behöver dig: trasiga tjänster, en nästan full disk, en kernel som väntar på omstart, säkerhetsmeddelanden, gamla säkerhetskopior, en disk som håller på att gå sönder, btrfs-fel, program som stängts när minnet tog slut och mycket mer. Problem och varningar ger en notis. Info syns i appletens popup och i `ai-health`.

## Det du gör själv

| Hur ofta | Vad | Kommando |
|---|---|---|
| När hälsokollen säger till | Fråga agenten. *Ask the agent* i notisen öppnar frågan i en terminal | `ai vad betyder varningen om …?` |
| När säkerhetsmeddelanden eller nya recept dyker upp | Uppgradera paketen. Snapshoten före gör det ofarligt | `sudo lpkg upgrade` |
| Efter en uppgradering | Starta om det som kör gamla filer, eller hela datorn efter en ny kernel | `ai-restarts` |
| Ungefär varje vecka | Flatpak-programmen. COSMIC Store visar dem också | `flatpak update` |
| Ungefär varje vecka | Koppla in backupdisken | `ai-backup` visar när den senaste kopian togs |
| Några gånger om året, eller när disken blir full | Rensa lpkg:s cache från gamla versioner | `sudo lpkg clean` |
| Två gånger om året | Leta efter BIOS-uppdateringar från live-USB-minnet | Se [Firmware](#firmware) nedan |
| En gång | Registrera backupdisken | `sudo ai-backup enroll` |
| Vid behov | Byt tangentbordslayout. Svenska gäller från början, också på inloggningsskärmen | COSMIC:s inställningar, Inmatningsenheter, Tangentbord ([minne.md](minne.md#tangentbordet)) |
| Vid behov | Fler språk i stavningskontrollen. Svenska och engelska finns från början | Lägg `.dic` och `.aff` från [LibreOffices ordlistor](https://github.com/LibreOffice/dictionaries) i `/usr/share/hunspell` |
| Vid behov | Spara batteriet när datorn mest sitter i laddaren | Be agenten slå på sparläget, eller `echo 'mode = long-life' \| sudo tee /etc/battery-charge.conf` |
| Vid behov | Skanna ett papper. De flesta nätverksskrivare med skanner hittas av sig själva | Dokumentskanner (`flatpak install flathub org.gnome.SimpleScan`), se [bygglistan](bygglista.md) fas 6 steg 11 |

## När något går fel

| Läge | Gör så här |
|---|---|
| En uppdatering eller ändring gjorde något sämre | `ai-snapshot list`, sedan `sudo ai-snapshot rollback <id>` och starta om. Rollbacken gäller `/`, inte `/home`. Journalen och Flatpak-programmen följer med som de är, så du kan läsa vad som hände före. Ta bort den gamla roten när allt fungerar ([agent.md](agent.md#snapshots)) |
| En fil i hemkatalogen är borta eller förstörd | `sudo ai-backup list`, sedan `sudo ai-backup restore …` från en snapshot av `/home` |
| Agenten ändrade en konfigurationsfil | `ai-changes` listar ändringarna, `sudo ai-changes undo <id>` ångrar en |
| Datorn startar inte alls | `/boot` ligger i `@`, så en rollback tar också tillbaka den förra kerneln. Starta live-USB-minnet och byt `@` mot en snapshot för hand, som [agent.md](agent.md#snapshots) beskriver |
| Skrivbordet eller inloggningsskärmen startar inte | Ctrl+Alt+F3 ger en konsol. Logga in, anslut till nätet med `nmtui` och fråga agenten med `ai`. `journalctl -b -u greetd` visar varför inloggningsskärmen stannade |
| Ett USB-minne syns inte i filhanteraren | `lsblk` visar om kerneln ser det, och `udisksctl status` om UDisks gör det. Monteras det inte: `journalctl -b -u udisks2` |
| Nätet är nere och agenten behöver en modell | `sudo ai-local on` byter till den lokala modellen på RTX 5060 |
| En disk eller btrfs rapporterar fel | Säkerhetskopiera först (`sudo ai-backup run`), fråga sedan agenten |

Allt agenten gör loggas i journalen med den anledning den angav: `journalctl -u ai-goose`.

## Firmware

LFS-systemet har inte fwupd (det finns inte i BLFS). BIOS-uppdateringar görs i stället från live-USB-minnet från bygglistans fas 0. Lenovo lägger ut BIOS för laptopen på LVFS, som fwupd hämtar från. LVFS har ingen firmware för SSD:n, webbkameran eller fingeravtrycksläsaren (provat 2026-12-11, [att-prova.md](att-prova.md) A20).

1. Sätt i laddaren och starta från live-USB-minnet (F12 vid start).
2. Anslut till nätet och kör:
   ```bash
   sudo apt install fwupd          # om den saknas i live-sessionen
   fwupdmgr refresh
   fwupdmgr get-updates            # "No updates available" betyder att du har den senaste
   fwupdmgr update                 # lägger uppdateringen på EFI-partitionen
   ```
3. Starta om. Uppdateringen installeras innan något system startar; skärmen visar Lenovos förlopp. Stäng inte av datorn under tiden.
4. Kontrollera efteråt i LFS: `cat /sys/class/dmi/id/bios_version /sys/class/dmi/id/bios_date`.

fwupd erbjuder också en ny *Secure Boot dbx*, Secure Boots spärrlista. Den gör ingen skillnad här, eftersom Secure Boot är avstängt (bygglistan, fas 0), så du kan hoppa över den. Efter en BIOS-uppdatering: kontrollera att Secure Boot fortfarande är av och grafikläget är Hybrid, eftersom en uppdatering kan återställa inställningarna.

