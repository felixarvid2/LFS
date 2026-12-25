# Minne: zram, systemd-oomd och spel

Laptopen har 16 GB minne. En webbläsare med många flikar, ett spel och den lokala modellen samtidigt räcker för att det ska ta slut. Utan något som säger ifrån börjar då kerneln flytta sidor fram och tillbaka till disken. Skrivbordet hackar och står till slut still, ibland i flera minuter, innan kernelns OOM-killer tar något, och det kan vara fel program.

Receptet `desktop-defaults` ger tre saker för minnet, en månatlig kontroll av filsystemet, en räddningskernel och tangentbordslayouten i COSMIC:

| Del | Vad den gör |
|---|---|
| zram-swap | Komprimerad swap i minnet: halva minnet, högst 8 GB, med zstd. Används före swap-partitionen och är mycket snabbare än den |
| systemd-oomd | Stänger det program som får datorn att gå i sirap, innan skrivbordet fryser |
| sysctl | `vm.max_map_count` för spel, och swap-inställningar som passar zram |
| btrfs scrub | En gång i månaden kontrolleras alla checksummor på `/`, se [Diskhälsa i agent.md](agent.md#diskhälsa) |
| Räddningskernel | Sparar den senaste kerneln som fungerade till GRUB-menyn, se [Räddningskerneln i kernel.md](kernel.md#räddningskerneln) |
| Tangentbord | Svensk layout i COSMIC och på inloggningsskärmen, se [Tangentbordet](#tangentbordet) |

```bash
lpkg install desktop-defaults
```

Installationen startar zram-swap och systemd-oomd direkt. Användarnas egna inställningar för oomd gäller från nästa inloggning.

## zram

`zram-swap.service` kör `/usr/libexec/zram-swap`, som skapar en zram-enhet, gör den till swap och slår på den med prioritet 100. Swap-partitionen har negativ prioritet, så kerneln fyller zram först. Med zstd ryms ungefär tre gånger så mycket som zram tar av minnet, så 8 GB zram kostar som mest runt 3 GB riktigt minne när den är full.

zstd för zram kräver `CONFIG_ZRAM_BACKEND_ZSTD`, som står i `recipes/linux/ai-native.config` sedan det här receptet kom. En äldre kernel ger lzo-rle i stället, och skriptet tar det utan att klaga.

```bash
zram-swap status            # zramctl och /proc/swaps
systemctl edit zram-swap    # [Service] Environment=ZRAM_PERCENT=25 ZRAM_MAX_MIB=4096
```

Swap-partitionen behövs fortfarande: när zram är full, och för viloläge till disk om du sätter upp det.

## systemd-oomd

systemd-oomd läser PSI (`/proc/pressure/memory`): hur stor del av tiden program väntar på minne. LFS bygger oomd med systemd, men stänger inte på det. Receptet slår på det med Fedoras inställningar:

| Fil | Regel |
|---|---|
| `/usr/lib/systemd/system/system.slice.d/10-oomd-per-slice-defaults.conf` | En systemtjänst som väntar på minne mer än 80 % av tiden i 20 sekunder stängs |
| `/usr/lib/systemd/user/slice.d/10-oomd-per-slice-defaults.conf` | Samma för användarnas program |
| `/usr/lib/systemd/user/app.slice.d/10-oomd-app-slice-swap-defaults.conf` | När swap är fylld till 90 % stängs det program som använder mest swap |
| `/usr/lib/systemd/oomd.conf.d/10-oomd-defaults.conf` | 20 sekunder i stället för 30 |

COSMIC startar varje program från dockan, app-biblioteket och startprogrammet som en egen enhet, `app-<id>@<slump>.service` i `app.slice` (libcosmic, `cosmic-launch`). Därför stänger oomd ett program och inte hela sessionen. Agenten (`ai-goose.service`) har `ManagedOOMPreference=avoid` och stängs sist. D-Bus, NetworkManager, logind, polkit och greetd har `omit` och stängs aldrig av oomd, eftersom skrivbordet slutar fungera utan dem. Den lokala modellen (`ai-llm.service`) har `OOMScoreAdjust=500`, så att kernelns OOM-killer tar den före dina program om det går så långt.

Hälsokollen läser journalen efter systemds meddelanden om att oomd eller kernelns OOM-killer har dödat processer, och säger till med en varning per program: "org.mozilla.firefox was closed: the memory ran out". Fråga agenten vad som tog minnet.

```bash
oomctl                                   # vad oomd övervakar och trycket just nu
journalctl -u systemd-oomd              # oomds egna beslut
journalctl MESSAGE_ID=d989611b15e44c9dbf31e3c81256e4ed   # vad som stängdes
```

## sysctl

`/usr/lib/sysctl.d/50-desktop-defaults.conf`:

| Inställning | Värde | Varför |
|---|---|---|
| `vm.max_map_count` | 1048576 | Spel via Proton och vissa spelmotorer behöver fler minnesområden än standardvärdet 65530, och kraschar annars utan förklaring. Samma som Fedora |
| `vm.swappiness` | 180 | Swap till zram är billigt: flytta hellre undan anonymt minne än att kasta filcache |
| `vm.page-cluster` | 0 | Läs en sida i taget från zram, inte åtta |
| `vm.watermark_boost_factor`, `vm.watermark_scale_factor` | 0, 125 | Frigör minne lite tidigare och jämnare |

De tre sista är värdena från Arch-wikins sida om zram, som i sin tur är Pop!_OS:s.

## Prova

`tools/provning/prova-minne.sh` (A19 i [att-prova.md](att-prova.md)) låter oomd stänga ett provprogram på riktigt, i en egen slice med lite minne och utan swap, och kontrollerar att hälsokollen ser det. Resten av systemet påverkas inte.

## Tangentbordet

Receptet ligger här för att det också är en standardinställning för vardagen, fast det inte har med minnet att göra.

COSMIC sparar tangentbordslayouten för varje användare i `~/.config/cosmic/com.system76.CosmicComp/v1/xkb_config` när du väljer en i inställningarna. Innan dess är layouten tom, och då väljer xkbcommon amerikansk layout. Det gäller också inloggningsskärmen, som läser layouten från den användare du loggar in som. Den första inloggningen sker alltså med amerikansk layout, och ett lösenord med å, ä, ö, @ eller / blir fel.

`desktop-defaults` installerar därför ett standardvärde för hela systemet i `/usr/share/cosmic/com.system76.CosmicComp/v1/xkb_config`, med layouten `se`. COSMIC läser det när användaren inte har någon egen fil, och ditt val i inställningarna går före.

En annan layout väljs när receptet byggs:

```bash
sudo XKB_LAYOUT=us lpkg install desktop-defaults
sudo XKB_LAYOUT=se XKB_VARIANT=nodeadkeys lpkg install desktop-defaults   # utan döda tangenter
sudo XKB_LAYOUT=se,us lpkg install desktop-defaults                         # två layouter
```

Konsolens layout är separat och står i `/etc/vconsole.conf` (`KEYMAP=sv-latin1`, se [bygglistan](bygglista.md)).

