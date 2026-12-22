# Arkitektur

## Idé

Agenten ska kunna felsöka, konfigurera och administrera datorn, men **aldrig själv ha root**. Den arbetar via tydliga gränssnitt (MCP), och varje ändring den gör ska gå att godkänna, logga och ångra.

```
┌──────────────────────────────────────────────────────────────┐
│ Gränssnitt   ai ✓ · startprogram ✓ · panel-applet ✓          │
│              terminal ✓ · filhanterare ✓                     │
│              notiser ✓ · hälsokoll varje timme ✓             │
│              säkerhetsmeddelanden från LFS/BLFS ✓            │
├──────────────────────────────────────────────────────────────┤
│ Harness      goose serve (ACP på 127.0.0.1:3284)             │
│              Provider: Anthropic | OpenAI-kompatibel | lokal │
│              lokal ✓ = llama.cpp/Vulkan på RTX 5060 (reserv) │
├──────────────────────────────────────────────────────────────┤
│ Verktyg      MCP-servrar: systemd ✓ · packages ✓ ·           │
│              network ✓ · hardware ✓ · snapshot ✓             │
│              actions ✓ (omstart, nätverk, via polkit)        │
│              changes ✓ (/etc, paket, snapshot först)         │
├──────────────────────────────────────────────────────────────┤
│ Säkerhet     systemd-sandlåda · polkit · maskering av        │
│              känslig data · btrfs-snapshots · journald       │
├──────────────────────────────────────────────────────────────┤
│ System-API   systemd/D-Bus · NetworkManager · journald ·     │
│              lpkg (SQLite)                                   │
├──────────────────────────────────────────────────────────────┤
│ Bas          LFS 13.1-systemd · BLFS · Linux 7.3 ·           │
│              AMD iGPU + NVIDIA (PRIME offload)               │
└──────────────────────────────────────────────────────────────┘
```

## Varför goose som harness

| Alternativ | Bedömning |
|---|---|
| **goose** (Agentic AI Foundation/Linux Foundation, Apache-2.0, Rust) | **Valt.** Har över 85 leverantörer, bland annat Anthropic, OpenAI-kompatibla och lokala. Byggt kring MCP. Kan köras som CLI, headless och som ACP-server (`goose serve`) |
| Claude Agent SDK | Mycket mogen (hooks och behörigheter), men bara Claude. Det går emot kravet på att API:et ska gå att byta |
| Managed Agents | Loopen körs i molnet: fungerar inte offline, systemdata lämnar datorn, bara Claude |
| Egen loop eller bibliotek | Full kontroll, men mycket mer kod |

**Designprincipen är att harnessen ska vara utbytbar och obetrodd.** Allt som är specifikt för systemet ligger i **egna MCP-servrar** (`agent/`), och säkerheten upprätthålls där, i polkit och i systemd-sandlådan, inte i goose inställningar. Byter du harness följer verktygen med.

## Provider-lagret

`/etc/ai/agent.toml` anger leverantör och modell. Startskriptet `ai-goose-start` översätter det till goose miljövariabler:

| `type` | goose-provider | Nyckel |
|---|---|---|
| `anthropic` | `anthropic` | `ANTHROPIC_API_KEY` från credential |
| `openai-compatible` | `openai` + `OPENAI_HOST`/`OPENAI_BASE_PATH` | `OPENAI_API_KEY` från credential |
| `local` | `openai` mot `llama-server` på `127.0.0.1:8080` | ingen |

Den lokala varianten (llama.cpp med Vulkan på RTX 5060, `ai-llm.service`) är reserven när nätet ligger nere. Den löser problemet att agenten annars inte kan felsöka nätverket utan nätverk. `sudo ai-local on` byter till den tills nästa start, se [agent.md](agent.md#lokal-modell).

## Hemligheter

- **API-nyckeln** lagras krypterad med `systemd-creds` i `/etc/ai/credentials/*.cred`. Den dekrypteras bara in i tjänstens privata `$CREDENTIALS_DIRECTORY`.
- **ACP-serverns hemlighet** (`goose-secret`) slumpas av `ai-firstboot` på varje maskin, vid installationen av agenten eller vid första starten efter `ai-install`.
- **Ingen hemlighet** skrivs någonsin i klartext i en konfigurationsfil eller på en kommandorad.

## Sekretess

Allt en MCP-server returnerar går genom `redact.py` innan det når modellen. Det gäller:
- `password=`, `psk=`, `token:` och liknande
- PEM-nycklar och `Authorization:`-huvuden
- inloggningsuppgifter i URL:er
- kända tokenformat (Anthropic, OpenAI, GitHub, AWS, Slack och JWT)
- egna regler i `[privacy]`, till exempel personnummer

## Säkerhetsmodell och riskklasser

Se [agent.md](agent.md#säkerhetsmodell).

## Pakethantering

Agenten "hanterar program" via `lpkg`. MCP-servern `packages` läser lpkg:s databas i läsläge (installerade paket, ändrade filer, paket som behöver byggas om, nya recept). Installationer ska gå via en separat server bakom polkit, med en snapshot först. Se [lpkg.md](lpkg.md).
