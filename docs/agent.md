# AI-agenten: installation och konfiguration

## Komponenter

| Del | Fil | Vad den gör |
|---|---|---|
| Harness | `goose serve` (`recipes/goose`) | Agent-loopen, kontakten med leverantören och ACP-servern på `127.0.0.1:3284` |
| Starter | `ai-goose-start` (`agent/src/ai_agent/goose_launcher.py`) | Läser `/etc/ai/agent.toml` och hemligheterna och startar `goose serve` |
| Tjänst | `ai-goose.service` | Kör som användaren `ai` i en hårt låst systemd-sandlåda |
| Verktyg | `ai-mcp-systemd` (`agent/src/ai_agent/mcp_systemd.py`) | Läser units, status, journal och boot-tider. Ändrar ingenting |
| Maskering | `agent/src/ai_agent/redact.py` | Ersätter lösenord, wifi-nycklar, tokens och privata nycklar med `[REDACTED]` innan något skickas till modellen |
| Konfiguration | `/etc/ai/agent.toml` | Leverantör, modell, goose-läge och sekretessregler |

## Installation

Förutsättningar:
- LFS-systemet med make-ca, så att HTTPS fungerar
- systemd och Python 3
- goose installerat med `lpkg install goose`

```bash
sudo /usr/src/ai-native-lfs/system/install-agent.sh
sudoedit /etc/ai/agent.toml          # välj leverantör och modell
sudo ai-set-key                      # API-nyckeln krypteras med systemd-creds
sudo systemctl enable --now ai-goose
journalctl -u ai-goose -f
```

Skriptet `install-agent.sh` gör följande:
- skapar användaren `ai`
- installerar `ai-agent` i `/opt/ai/venv`
- lägger konfigurationen i `/etc/ai/` och goose-konfigurationen i `/var/lib/ai/.config/goose/`
- skapar ACP-hemligheten (`goose-secret`)
- installerar enheten

## Leverantörer

```toml
[provider]
type = "anthropic"            # Claude via Anthropics API
model = "claude-opus-5-5"
```
```toml
[provider]
type = "openai-compatible"    # OpenAI, OpenRouter, vLLM, LiteLLM …
model = "<modellnamn>"
base_url = "https://api.example.com"
base_path = "v1/chat/completions"
```
```toml
[provider]
type = "local"                # llama-server på RTX 5060 (http://127.0.0.1:8080)
model = "<gguf-modellens namn>"
```

**Lokal leverantör utan API-nyckel.** Enheten kräver annars credential-filen `api-key`. Skapa en drop-in med `systemctl edit ai-goose`:
```ini
[Service]
LoadCredentialEncrypted=
LoadCredentialEncrypted=goose-secret:/etc/ai/credentials/goose-secret.cred
```

**API-nyckel för Claude.** Skapa en nyckel i Claude Console och lagra den med `ai-set-key`. Nyckeln skrivs aldrig i klartext till disk, utan läses från `$CREDENTIALS_DIRECTORY` när tjänsten startar.

## Säkerhetsmodell

Harnessen räknas som **obetrodd**. En loggrad eller webbsida kan innehålla instruktioner (prompt injection), så säkerheten får inte bero på att modellen beter sig väl.

1. **Sandlådan** i `ai-goose.service`:
   - användaren `ai` saknar privilegier och capabilities (`NoNewPrivileges`)
   - `ProtectSystem=strict` och `ProtectHome=yes`
   - agenten får bara skriva till `/var/lib/ai`
   - systemanrop filtreras
2. **Läsande verktyg** (som `ai-mcp-systemd`) är markerade `readOnlyHint` och får köras utan att fråga.
3. **Skrivande verktyg** (kommande) går via polkit. Du godkänner i Plasmas egen dialog, och en btrfs-snapshot tas först.
4. **Maskering av känslig data** sker i varje MCP-server innan utdata lämnar datorn.
5. **Spårbarhet:** MCP-servrarna loggar varje verktygsanrop med namn och argument (`ai-mcp-systemd: tool=… args=…`) till stderr. Kontrollera att goose skickar det vidare till journalen (`journalctl -u ai-goose`).

Riskklasser:

| Klass | Exempel | Policy |
|---|---|---|
| Läsa | loggar, status, paketlista | Automatiskt |
| Ångringsbart | starta om en tjänst, ansluta till wifi | Bekräftas via polkit |
| Systemändring | installera paket, ändra i `/etc` | Bekräftas via polkit, snapshot tas först |
| Destruktivt | partitionera, ta bort användare | Agenten får bara föreslå kommandot |

## MCP-servern `systemd`

| Verktyg | Beskrivning |
|---|---|
| `system_state` | running/degraded, antal trasiga units, kernelversion |
| `failed_units` | Units i läget failed. Börja här vid fel |
| `list_units` | Filtrera på läge och typ |
| `unit_status` | Egenskaper, exitstatus, beroenden och senaste loggrader |
| `journal` | Filtrera på unit, prioritet, tid (`-2h`, `today`), boot (0, -1), regex, eller bara kernelmeddelanden |
| `boot_performance` | Hur lång tid boot tog, och de långsammaste units |

Den kan testas fristående, till exempel med `npx @modelcontextprotocol/inspector /opt/ai/venv/bin/ai-mcp-systemd`.

## Öppna punkter att verifiera på systemet

- **Tillägget `developer`:** `goose serve` laddar det som standard (`--with-builtin`). Kontrollera om `enabled: false` i `config.yaml` respekteras. Om inte, välj ett ofarligt inbyggt tillägg via `[goose] builtins`. Sandlådan begränsar oavsett vad ett skal kan göra.
- **Vilka tillägg servern använder:** kontrollera att sessioner som skapas via ACP laddar tilläggen från `config.yaml`.
- **Godkännandelägen:** exakt vad goose olika lägen (`auto`, `approve`, `smart_approve` och `chat`) gör.
- **Loggning:** kontrollera att stderr från MCP-servrarna (granskningsraderna) hamnar i journalen.
