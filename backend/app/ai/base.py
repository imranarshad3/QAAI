"""Provider-neutral AI interface and normalized error taxonomy.

AI_PROVIDERS.md: adapters map a common request onto a provider API. All
provider-specific parsing stays inside the adapter. Nothing above this layer
knows which provider answered.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class AIErrorCode(StrEnum):
    invalid_credentials = "INVALID_CREDENTIALS"
    rate_limit = "RATE_LIMIT"
    quota_exhausted = "QUOTA_EXHAUSTED"
    model_unavailable = "MODEL_UNAVAILABLE"
    timeout = "TIMEOUT"
    invalid_response = "INVALID_RESPONSE"
    network_error = "NETWORK_ERROR"
    provider_error = "PROVIDER_ERROR"
    invalid_request = "INVALID_REQUEST"
    not_configured = "NOT_CONFIGURED"
    content_filtered = "CONTENT_FILTERED"


# Retrying these cannot succeed without a human changing something, so the
# router must not retry or burn a fallback attempt on them.
TERMINAL_ERRORS = frozenset({
    AIErrorCode.invalid_credentials,
    AIErrorCode.quota_exhausted,
    AIErrorCode.invalid_request,
    AIErrorCode.not_configured,
    AIErrorCode.content_filtered,
})

RETRYABLE_ERRORS = frozenset({
    AIErrorCode.rate_limit,
    AIErrorCode.timeout,
    AIErrorCode.network_error,
    AIErrorCode.provider_error,
    AIErrorCode.invalid_response,
})


class AIError(Exception):
    """Normalized provider failure. The message is already redacted."""

    def __init__(self, code: AIErrorCode, message: str, *, provider: str = "",
                 status_code: int | None = None, retry_after_s: float | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.retry_after_s = retry_after_s

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE_ERRORS

    def __str__(self) -> str:
        return f"[{self.provider or '?'}:{self.code}] {self.message}"


@dataclass(slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(slots=True)
class AIResponse:
    text: str
    model: str
    provider: str
    usage: Usage = field(default_factory=Usage)
    # Set when the adapter had to salvage JSON from prose.
    recovered_json: bool = False
    raw_finish_reason: str = ""


@dataclass(slots=True)
class HealthResult:
    ok: bool
    message: str
    provider: str
    models_available: int | None = None


class AIProvider(abc.ABC):
    """One adapter per provider family."""

    name: str = "base"

    def __init__(self, api_key: str | None, *, base_url: str | None = None,
                 settings: dict[str, Any] | None = None):
        self._api_key = api_key
        # settings first: a subclass's default_base_url reads it.
        self.settings = settings or {}
        self.base_url = (base_url or self.default_base_url).rstrip("/")

    @property
    def default_base_url(self) -> str:
        raise NotImplementedError

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def _require_key(self) -> str:
        if not self._api_key:
            raise AIError(
                AIErrorCode.not_configured,
                f"No API key is configured for {self.name}.",
                provider=self.name,
            )
        return self._api_key

    @abc.abstractmethod
    async def generate_text(self, *, system_prompt: str, user_prompt: str, model: str,
                            timeout: float, max_output_tokens: int | None = None,
                            temperature: float | None = None) -> AIResponse: ...

    @abc.abstractmethod
    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict[str, Any], model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse: ...

    @abc.abstractmethod
    async def health_check(self, *, timeout: float = 15.0) -> HealthResult: ...

    @abc.abstractmethod
    async def list_models(self, *, timeout: float = 20.0) -> list[str]: ...
