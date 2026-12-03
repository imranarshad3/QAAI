"""Secret redaction. Used by logging, audit metadata, reports and fix prompts.

SECURITY_AND_SAFETY.md §3: secrets must be redacted from logs, errors, audit
metadata and reports, and must never be echoed back to a client.
"""

from __future__ import annotations

import re
from typing import Any

MASK = "***REDACTED***"

# Header/field names whose values must never be stored or logged.
SENSITIVE_KEYS = {
    "authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key",
    "api_key", "apikey", "api-key", "key", "secret", "token", "access_token",
    "refresh_token", "id_token", "password", "passwd", "pwd", "credential",
    "credentials", "session", "sessionid", "session_id", "csrf", "x-csrf-token",
    "private_key", "client_secret", "auth",
}

# Value-shaped secrets, caught even when the key name is innocent.
_VALUE_PATTERNS = [
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}\b"),          # OpenAI-style
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"),                    # Google API key
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),                       # Groq
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]{20,}\b"),                  # NVIDIA
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]+"),  # JWT
]

# Query/fragment params stripped from stored URLs.
SENSITIVE_QUERY_PARAMS = {
    "token", "access_token", "key", "api_key", "password", "secret", "code",
    "sig", "signature",
}


def redact_text(text: str) -> str:
    if not text:
        return text
    for pat in _VALUE_PATTERNS:
        text = pat.sub(MASK, text)
    return text


def redact_url(url: str) -> str:
    """Strip sensitive query params from a URL but keep it recognisable."""
    if not url or "?" not in url:
        return redact_text(url)
    base, _, query = url.partition("?")
    parts = []
    for pair in query.split("&"):
        name, sep, _value = pair.partition("=")
        if name.lower() in SENSITIVE_QUERY_PARAMS:
            parts.append(f"{name}={MASK}")
        else:
            parts.append(pair)
    return redact_text(base + "?" + "&".join(parts))


def redact(value: Any, _depth: int = 0) -> Any:
    """Recursively redact a structure. Safe for audit metadata and run evidence."""
    if _depth > 12:
        return MASK
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and k.lower().replace("-", "_") in {
                s.replace("-", "_") for s in SENSITIVE_KEYS
            }:
                out[k] = MASK
            else:
                out[k] = redact(v, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v, _depth + 1) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def mask_key(key: str | None) -> str | None:
    """Show only enough of a key to confirm which one is configured."""
    if not key:
        return None
    if len(key) <= 8:
        return MASK
    return f"{key[:4]}…{key[-4:]}"
