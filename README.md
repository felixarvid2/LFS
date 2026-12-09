# AI-native Linux From Scratch

Ett eget Linux-system byggt från källkod enligt **LFS 13.1-systemd** och **BLFS 13.1**, där en **lokal AI-agent** är en central del av systemet. Agenten kan felsöka, konfigurera nätverk, hantera program och administrera datorn.

Målhårdvara: laptop med AMD Ryzen 7 och Radeon iGPU, NVIDIA RTX 5060 Laptop (8 GB), 16 GB RAM och UEFI.

```
KDE Plasma (Wayland): KRunner, widget, polkit-dialoger
        │ ACP
goose serve  ──►  provider: Anthropic / OpenAI-kompatibel / lokal llama.cpp (RTX 5060)
        │ MCP
egna MCP-servrar: systemd · (network · packages · hardware · snapshot – kommande)
        │ polkit + riskklasser + btrfs-snapshots
LFS 13.1 + BLFS · Linux 7.3 + NVIDIA open modules · AMD iGPU för skärmen
```

## Innehåll

| Katalog | Innehåll |
|---|---|
| [`docs/bygglista.md`](docs/bygglista.md) | **Börja här.** Hela bygget i rätt ordning, med länkar till LFS, BLFS och GLFS |
| [`docs/arkitektur.md`](docs/arkitektur.md) | Hur agenten, säkerhetsmodellen och provider-lagret hänger ihop |
| [`docs/kernel.md`](docs/kernel.md) | Kernelval, konfiguration för laptopen, firmware och GRUB med btrfs |
| [`docs/nvidia-hybrid.md`](docs/nvidia-hybrid.md) | AMD och NVIDIA: PRIME offload, strömsparläge, verifiering och felsökning |
| [`docs/lpkg.md`](docs/lpkg.md) | Pakethanteraren `lpkg` och receptformatet |
| [`docs/agent.md`](docs/agent.md) | Installera och konfigurera AI-agenten |
| `lpkg/` | Pakethanteraren `lpkg` (Python, bara standardbiblioteket) och tester |
| `recipes/` | Recept: `linux`, `linux-firmware`, `libglvnd`, `nvidia-open`, `nvidia-utils`, `switcheroo-control`, `goose` |
| `agent/` | Python-paketet `ai-agent`: MCP-servern för systemd, maskering av känslig data och startskriptet för goose |
| `system/` | Systemd-enhet, goose-konfiguration, `agent.toml`, `ai-set-key` och `install-agent.sh` |

## Status

| Del | Status |
|---|---|
| `lpkg` (bygga, installera, uppgradera, ta bort, beroenden, kernel-ombyggnad) | Fungerar, 10 automatiska tester |
| `ai-agent`: MCP-servern för systemd, maskering av känslig data, konfiguration, startskript för goose | Fungerar, 30 automatiska tester. MCP-servern är provkörd över stdio |
| Kernel 7.3.8 | `ai-native.config` och `hardware.config` (från laptopens `lsmod.txt`) validerade genom receptets egna steg, alla 102 + 66 symboler stämmer. Kerneln och `nvidia-open` är provkompilerade med receptets kommandon, men inte startade på målet. Byggd med `lpkg` på laptopen: drivrutiner för wifi och ljud finns med, se [`docs/provbygge.md`](docs/provbygge.md) |
| Receptet för `libglvnd` | Byggt och installerat med `lpkg` (rökprov) |
| Recepten för `linux`, `linux-firmware`, `nvidia-*` och `switcheroo-control` | Kontrollsummor verifierade. **Inte byggda på målhårdvaran än** |
| Receptet för `goose` | Version 1.62.0. Byggt och installerat med `lpkg` på laptopen under Pop!_OS, se [`docs/provbygge.md`](docs/provbygge.md). Inte byggt på LFS |
| goose-konfigurationen | Provkörd mot goose 1.62.0 (tillägg, godkännandelägen, loggning), se [`docs/agent.md`](docs/agent.md). `ai-goose.service` provad som riktig systemenhet under Pop!_OS |

## Kom igång (utveckling)

```bash
# Tester för lpkg
python3 -m pytest lpkg/tests

# Tester för agentpaketet
python3 -m venv .venv && .venv/bin/pip install -e 'agent[test]'
.venv/bin/python -m pytest agent/tests
```
