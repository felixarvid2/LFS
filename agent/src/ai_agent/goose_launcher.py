"""Start `goose serve` with settings from /etc/ai/agent.toml.

Run by ai-goose.service. The provider, model and mode come from the agent
config; the API key and the ACP server secret come from systemd credentials
($CREDENTIALS_DIRECTORY), so they never appear in a config file or on a
command line.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import local
from .config import AgentConfig, ConfigError, load_config

GOOSE_SECRET_CREDENTIAL = "goose-secret"


class LaunchError(Exception):
    pass


def read_credential(name: str, required: bool = True) -> str | None:
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    path = Path(directory, name) if directory else None
    if path is None or not path.is_file():
        if required:
            raise LaunchError(
                f"credential '{name}' is missing. Create it with:\n"
                f"  systemd-creds encrypt --name={name} - /etc/ai/credentials/{name}.cred\n"
                f"and make sure the unit has LoadCredentialEncrypted={name}:...")
        return None
    return path.read_text().strip()


def uses_local(cfg: AgentConfig, flag: Path | None = None) -> bool:
    """[provider] type = "local", or `ai-local on` until off or reboot."""
    return cfg.provider.type == "local" or local.active(flag)


def provider_env(cfg: AgentConfig, api_key: str | None,
                 flag: Path | None = None) -> dict[str, str]:
    """Environment variables that select goose's provider and model."""
    p = cfg.provider
    if uses_local(cfg, flag):
        # llama-server (ai-llm.service) speaks the OpenAI API. A base_url in
        # [provider] still wins, for a llama-server of your own.
        own = p.type == "local" and p.base_url
        return {
            "GOOSE_PROVIDER": "openai",
            "GOOSE_MODEL": p.model if own else local.alias(cfg.local),
            "OPENAI_HOST": p.base_url if own else f"http://127.0.0.1:{cfg.local.port}",
            # llama-server ignores the key, but goose expects one to be set.
            "OPENAI_API_KEY": "local",
        }
    env = {"GOOSE_MODEL": p.model}
    if p.type == "anthropic":
        if not api_key:
            raise LaunchError("provider 'anthropic' needs an API key credential")
        env |= {"GOOSE_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": api_key}
        if p.base_url:
            env["ANTHROPIC_HOST"] = p.base_url
    elif p.type == "openai-compatible":
        env |= {
            "GOOSE_PROVIDER": "openai",
            "OPENAI_HOST": p.base_url,
            "OPENAI_API_KEY": api_key,
        }
        if p.base_path:
            env["OPENAI_BASE_PATH"] = p.base_path
    else:  # parse_config already rejects this
        raise LaunchError(f"unknown provider type {p.type}")
    return env


def build_command(cfg: AgentConfig, goose: str) -> list[str]:
    argv = [goose, "serve", "--host", cfg.goose.host, "--port", str(cfg.goose.port)]
    if cfg.goose.builtins:
        argv += ["--with-builtin", ",".join(cfg.goose.builtins)]
    return argv


def build_env(cfg: AgentConfig, base: dict[str, str],
              flag: Path | None = None) -> dict[str, str]:
    on_local = uses_local(cfg, flag)
    api_key = None if on_local else read_credential(cfg.provider.credential)
    env = dict(base)
    env |= provider_env(cfg, api_key, flag)
    env |= {
        "GOOSE_MODE": cfg.goose.mode,
        "GOOSE_DISABLE_KEYRING": "1",
        # Telemetry is opt-in in goose; make "off" independent of its config.
        "GOOSE_TELEMETRY_OFF": "1",
        "GOOSE_SERVER__SECRET_KEY": read_credential(GOOSE_SECRET_CREDENTIAL),
    }
    return env


def main() -> int:
    try:
        cfg = load_config()
        goose = shutil.which("goose") or "/usr/bin/goose"
        env = build_env(cfg, dict(os.environ))
        argv = build_command(cfg, goose)
    except (ConfigError, LaunchError) as exc:
        print(f"ai-goose-start: {exc}", file=sys.stderr)
        return 1
    which = (f"local model={env['GOOSE_MODEL']} at {env['OPENAI_HOST']}"
             + (" (ai-local on)" if local.active() else "")) if uses_local(cfg) \
        else f"{cfg.provider.type} model={cfg.provider.model}"
    print(f"ai-goose-start: provider={which} "
          f"mode={cfg.goose.mode} listen={cfg.goose.host}:{cfg.goose.port}", file=sys.stderr)
    os.execve(goose, argv, env)
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
