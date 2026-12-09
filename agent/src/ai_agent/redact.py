"""Remove secrets from text before it is sent to a language model.

Everything an MCP tool returns ends up in a request to the model provider, so
every tool passes its output through :func:`redact`. The built-in rules cover
the usual secrets in logs and configuration files; more can be added in
/etc/ai/agent.toml under [privacy] (see config.py).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

REDACTED = "[REDACTED]"

DEFAULT_KEYS = (
    "password", "passwd", "pwd", "psk", "passphrase", "secret", "token",
    "api_key", "apikey", "api-key", "auth_key", "client_secret", "access_key",
    "private_key", "wep-key0", "wep-key1", "wep-key2", "wep-key3",
)

_PEM = re.compile(
    r"-----BEGIN ([A-Z0-9 ]*)PRIVATE KEY-----.*?-----END \1PRIVATE KEY-----", re.S)
_AUTH_HEADER = re.compile(r"(?i)\b(authorization\s*:\s*(?:bearer|basic|token)\s+)\S+")
_URL_CREDENTIALS = re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@", re.I)
_TOKENS = re.compile(
    r"\b(?:"
    r"sk-ant-[A-Za-z0-9_\-]{10,}"          # Anthropic
    r"|sk-[A-Za-z0-9_\-]{20,}"             # OpenAI-style
    r"|gh[pousr]_[A-Za-z0-9]{20,}"         # GitHub
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"      # Slack
    r"|AKIA[0-9A-Z]{16}"                   # AWS access key id
    r"|eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"  # JWT
    r")")


def _key_value_pattern(keys: Iterable[str]) -> re.Pattern[str]:
    alternatives = "|".join(sorted((re.escape(k) for k in keys), key=len, reverse=True))
    # key=value, key: value, JSON "key": "value". A plain space is not a
    # separator: "Failed password for user" must stay readable.
    return re.compile(
        rf"(?i)([\"']?\b(?:{alternatives})\b[\"']?\s*[=:]\s*)"
        r"(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;}\]]+)")


class Redactor:
    def __init__(self, extra_keys: Iterable[str] = (), extra_patterns: Iterable[str] = ()):
        self._kv = _key_value_pattern([*DEFAULT_KEYS, *extra_keys])
        self._extra = [re.compile(p) for p in extra_patterns]

    def __call__(self, text: str) -> str:
        if not text:
            return text
        text = _PEM.sub("[REDACTED PRIVATE KEY]", text)
        text = _AUTH_HEADER.sub(rf"\1{REDACTED}", text)
        text = _URL_CREDENTIALS.sub(rf"\1{REDACTED}@", text)
        text = _TOKENS.sub(REDACTED, text)
        text = self._kv.sub(self._replace_value, text)
        for pattern in self._extra:
            text = pattern.sub(REDACTED, text)
        return text

    @staticmethod
    def _replace_value(match: re.Match[str]) -> str:
        value = match.group(2)
        if value == REDACTED or value.startswith("[REDACTED"):
            return match.group(0)
        quote = value[0] if value[:1] in ("'", '"') else ""
        return f"{match.group(1)}{quote}{REDACTED}{quote}"


_default: Redactor | None = None


def default_redactor() -> Redactor:
    """The redactor configured from /etc/ai/agent.toml (cached)."""
    global _default
    if _default is None:
        from .config import load_config

        privacy = load_config().privacy
        _default = Redactor(privacy.redact_keys, privacy.redact_patterns)
    return _default


def redact(text: str) -> str:
    return default_redactor()(text)
