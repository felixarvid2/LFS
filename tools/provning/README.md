# Provskript för laptopen

Skripten som användes för proven i [`docs/provbygge.md`](../../docs/provbygge.md), och deras utdata. De är skrivna för att köras från `/home/felix/lfs-provning` på laptopen under Pop!_OS, med kernel- och goose-paketen från `lpkg` i samma mapp. Sökvägarna står överst i varje skript.

| Fil | Vad den gör |
|---|---|
| `prova-lfs.sh` | **På LFS-systemet**, från live-minnet eller installerat: kontrollerar det i avsnitt B i `docs/att-prova.md` som ett program kan läsa av (start, filsystem, TPM, grafik, wifi, ljud, agenten, program). Ändrar ingenting. Resultatet hamnar i hemkatalogen. `bash /usr/src/ai-native-lfs/tools/provning/prova-lfs.sh` |
| `prova-agent.sh` | Installerar agenten med `system/install-agent.sh`, provar `ai-goose.service` som systemenhet och tar bort allt igen |
| `fake_llm.py`, `acp_client.py` | Låtsasmodell (OpenAI-kompatibel) och ACP-klient som provet använder |
| `prova-mcp.py` | Kör varje verktyg i MCP-servrarna `hardware`, `network` och `packages` en gång och skriver ut vad agenten skulle se. Ändrar ingenting och skickar inget. Kör som vanlig användare, se början av filen |
| `prova-snapshot.sh` | Provar snapshot-delen med riktig polkit, utan att röra roten: testerna mot btrfs på en loop-enhet, polkit-regeln (`ai` ja, du nej) och `ai-snapshotd` som root med riktig `pkcheck`. Tar bort allt efteråt. `sudo bash tools/provning/prova-snapshot.sh` |
| `prova-actions.sh` | Provar de skrivande verktygen med riktig polkit, systemd och NetworkManager: regeln för `ai` och dig, `systemctl` som `ai` mot två provenheter, NetworkManagers behörigheter och `restart_service`. Startar inte om något riktigt och tar bort allt efteråt. `sudo bash tools/provning/prova-actions.sh` |
| `installera-kernel.sh` | Lägger in den byggda kerneln som engångs-startpost i systemd-boot, med en tjänst som kör `kerneltest.sh` |
| `kerneltest.sh` | Skriver wifi-, ljud-, TPM- och drivrutinsstatus till en fil |
| `ta-bort-kernel.sh` | Tar bort provkerneln igen |
| `resultat-agent.txt` | Utdata från systemenhetsprovet 2026-12-10 |
| `resultat-kernel.txt` | Utdata från starten av 7.3.8-ai 2026-12-10 |
| `jamforelse-pop-7.1.5.txt` | Samma mätning under Pop!_OS egen kernel |
| `installera-nvidia.sh` | Lägger till lpkg-byggda NVIDIA-moduler och firmware i provkerneln (tas bort av `ta-bort-kernel.sh`) |
| `prova-kringutrustning.sh` | Frågar sig igenom det som kräver händer: hörlurar, mikrofoner, HDMI, USB-C, Bluetooth, mobil som modem, handkontroll, NTFS |
| `resultat-mcp.txt`, `resultat-snapshot.txt` | Utdata från A3 och A4 i `docs/att-prova.md` (nätnamn och adresser maskade) |
