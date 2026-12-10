"""Agent configuration, read from /etc/ai/agent.toml.

The path can be overridden with the AI_AGENT_CONFIG environment variable.
A missing file means "all defaults".
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_PATH = "/etc/ai/agent.toml"

PROVIDER_TYPES = ("anthropic", "openai-compatible", "local")
GOOSE_MODES = ("auto", "approve", "smart_approve", "chat")


class ConfigError(Exception):
    pass


@dataclass
class ProviderConfig:
    type: str = "anthropic"
    model: str = "claude-opus-5-5"
    # For openai-compatible/local: scheme + host (+ port), e.g. http://127.0.0.1:8080
    base_url: str = ""
    # For openai-compatible: path of the chat completions endpoint
    base_path: str = ""
    # Name of the systemd credential holding the API key
    credential: str = "api-key"


@dataclass
class GooseConfig:
    mode: str = "approve"
    host: str = "127.0.0.1"
    port: int = 3284
    # Built-in goose extensions to enable (passed as --with-builtin).
    builtins: list[str] = field(default_factory=list)


@dataclass
class PrivacyConfig:
    # Extra key names whose values are redacted (key=value / key: value)
    redact_keys: list[str] = field(default_factory=list)
    # Extra regular expressions whose matches are redacted
    redact_patterns: list[str] = field(default_factory=list)
    # Paths tools must never read
    never_read: list[str] = field(default_factory=lambda: [
        "/etc/shadow", "/etc/gshadow", "/etc/NetworkManager/system-connections",
        "/etc/ai/credentials", "/root", "/home/*/.ssh", "/home/*/.gnupg",
    ])


@dataclass
class ChangesConfig:
    # Refuse the agent's file changes and package installs when no btrfs
    # snapshot can be taken first. false: only for systems without the
    # snapshot layout (e.g. testing under another distribution).
    require_snapshot: bool = True
    # lpkg and its recipes, for install_package.
    lpkg: str = "/usr/bin/lpkg"
    recipes: str = "/usr/src/ai-native-lfs/recipes"


@dataclass
class AgentConfig:
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    goose: GooseConfig = field(default_factory=GooseConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    changes: ChangesConfig = field(default_factory=ChangesConfig)


def _section(cls, data: dict, name: str):
    known = {f for f in cls.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"[{name}]: unknown keys: {', '.join(sorted(unknown))}")
    return cls(**data)


def parse_config(data: dict) -> AgentConfig:
    unknown = set(data) - {"provider", "goose", "privacy", "changes"}
    if unknown:
        raise ConfigError(f"unknown sections: {', '.join(sorted(unknown))}")
    cfg = AgentConfig(
        provider=_section(ProviderConfig, data.get("provider", {}), "provider"),
        goose=_section(GooseConfig, data.get("goose", {}), "goose"),
        privacy=_section(PrivacyConfig, data.get("privacy", {}), "privacy"),
        changes=_section(ChangesConfig, data.get("changes", {}), "changes"),
    )
    if not isinstance(cfg.changes.require_snapshot, bool):
        raise ConfigError("[changes] require_snapshot must be true or false")
    if cfg.provider.type not in PROVIDER_TYPES:
        raise ConfigError(f"[provider] type must be one of {', '.join(PROVIDER_TYPES)}")
    if cfg.provider.type == "openai-compatible" and not cfg.provider.base_url:
        raise ConfigError("[provider] type 'openai-compatible' needs base_url")
    if cfg.goose.mode not in GOOSE_MODES:
        raise ConfigError(f"[goose] mode must be one of {', '.join(GOOSE_MODES)}")
    return cfg


def load_config(path: str | os.PathLike | None = None) -> AgentConfig:
    path = Path(path or os.environ.get("AI_AGENT_CONFIG", DEFAULT_CONFIG_PATH))
    if not path.exists():
        return AgentConfig()
    try:
        return parse_config(tomllib.loads(path.read_text()))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
