# tools/iso: hela systemet till en ISO-fil

Bygger LFS 13.1-systemd och paketen i [bygglistan](../../docs/bygglista.md) och gör en fil att skriva till ett USB-minne. Kommandona läses ur böckernas HTML-sidor. Det som bygglistan ändrar står i `blfs.py`.

| Fil | Gör |
|---|---|
| `miljo.sh` | Platserna. Läses in av de andra skripten: `export ISO_ARBETE=/plats; . tools/iso/miljo.sh` |
| `forbered.sh` | Avbilden (btrfs), källkoden och användaren `lfs`. Kör först |
| `lfs.py` | Bokens kapitel 5–8. `lista`, `skript KAP/SIDA`, `bygg` |
| `grund.sh` | Kapitel 9 med svenska inställningar, repot och `lpkg` |
| `blfs.py` | Fas 3–6: BLFS-paketen och recepten. `lista`, `skript SIDA`, `hamta`, `bygg` |
| `slut.sh` | Slår på tjänsterna och tar bort det som bara hör till bygget |
| `gor_iso.py` | ISO-filen |
| `ihop.sh` | Hos mottagaren: sätter ihop en delad ISO-fil |
| `dela.sh` | Delar ISO-filen och lägger den på en gren, för en release |
| `prova-iso.sh` | Startar filen i qemu, med en tom disk att installera på |

```bash
sudo -s
export ISO_ARBETE=/stor/disk/iso; . tools/iso/miljo.sh
tools/iso/forbered.sh
tools/iso/lfs.py bygg && tools/iso/grund.sh && tools/iso/blfs.py hamta && tools/iso/blfs.py bygg
tools/iso/slut.sh && tools/iso/gor_iso.py ai-native-lfs.iso
```

- `bygg` stannar vid första felet och visar loggens slut. Rätta och kör samma kommando igen: klara steg hoppas över.
- Paketens egna testsviter körs inte, till skillnad från när du bygger för hand. Systemet är till för att prova och installera från; den som vill ha testerna följer boken.
- Systemet kompileras för `x86-64` utan `-march=native`, så att det går på andra datorer än byggdatorn.
- Bakom en proxy med eget certifikat: sätt `BYGG_CA=/sökväg/ca.crt` för `grund.sh`. `slut.sh` vägrar om certifikatet eller proxyn finns kvar i systemet.

## Release

Kräver bara `git push`. `.github/workflows/release.yml` gör releasen och tar bort grenen efteråt.

```bash
tools/iso/dela.sh packa ai-native-lfs.iso delar
tools/iso/dela.sh skicka delar v0.1.0      # grenen iso-v0.1.0
```

Lägg sedan texten i `docs/releases/v0.1.0.md` på `main`. Ändras filen senare byts bara texten.
