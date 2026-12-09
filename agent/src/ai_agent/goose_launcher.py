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

from .config import AgentConfig, ConfigError, load_config

GOOSE_SECRET_CREDENTIAL = "goose-secret"
LOCAL_DEFAULT_URL = "http://127.0.0.1:8080"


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


def provider_env(cfg: AgentConfig, api_key: str | None) -> dict[str, str]:
    """Environment variables that select goose's provider and model."""
    p = cfg.provider
    env = {"GOOSE_MODEL": p.model}
    if p.type == "anthropic":
        if not api_key:
            raise LaunchError("provider 'anthropic' needs an API key credential")
        env |= {"GOOSE_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": api_key}
        if p.base_url:
            env["ANTHROPIC_HOST"] = p.base_url
    elif p.type in ("openai-compatible", "local"):
        env |= {
            "GOOSE_PROVIDER": "openai",
            "OPENAI_HOST": p.base_url or LOCAL_DEFAULT_URL,
            # Local servers ignore the key but goose expects one to be set.
            "OPENAI_API_KEY": api_key or "local",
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


def build_env(cfg: AgentConfig, base: dict[str, str]) -> dict[str, str]:
    needs_key = cfg.provider.type != "local"
    api_key = read_credential(cfg.provider.credential, required=needs_key)
    env = dict(base)
    env |= provider_env(cfg, api_key)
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
    print(f"ai-goose-start: provider={cfg.provider.type} model={cfg.provider.model} "
          f"mode={cfg.goose.mode} listen={cfg.goose.host}:{cfg.goose.port}", file=sys.stderr)
    os.execve(goose, argv, env)
    return 0  # not reached


if __name__ == "__main__":
    sys.exit(main())
