"""AI routing: auto-select a model when none was picked.

Regression tests for the generation failure after a server restart: routes are
re-seeded with an empty model (the database is ephemeral), so generation failed
with "No model is selected" even though provider keys were configured. The
router now auto-selects the first model from a configured provider's live list.
No external HTTP is made: adapters are faked and build_provider is patched.
"""

from __future__ import annotations

import pytest

from app.ai.base import AIError, AIErrorCode, AIResponse
from app.ai.router import ProviderNotConfigured, ResolvedRoute, call_with_routing


class _FakeAdapter:
    """Minimal adapter stand-in: configurable key, model list, generate."""

    def __init__(self, *, configured: bool = True, models: list[str] | None = None,
                 list_error: Exception | None = None):
        self._configured = configured
        self._models = list(models or [])
        self._list_error = list_error
        self.list_calls = 0
        self.generate_calls: list[str] = []

    @property
    def configured(self) -> bool:
        return self._configured

    async def list_models(self, *, timeout: float = 20.0) -> list[str]:
        self.list_calls += 1
        if self._list_error is not None:
            raise self._list_error
        return list(self._models)

    async def generate_text(self, *, system_prompt: str, user_prompt: str, model: str,
                            timeout: float, max_output_tokens: int | None = None,
                            temperature: float | None = None) -> AIResponse:
        self.generate_calls.append(model)
        return AIResponse(text="ok", model=model, provider="fake")

    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict, model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse:
        self.generate_calls.append(model)
        return AIResponse(text="{}", model=model, provider="fake")


def _route(*, model: str = "", fallback_models: dict | None = None) -> ResolvedRoute:
    return ResolvedRoute(
        task_type="test_designer", provider="gemini", model=model,
        fallback_order=["groq", "nvidia", "openrouter"],
        temperature=None, max_output_tokens=None, timeout_s=10.0, max_retries=0,
        enabled=True, fallback_models=dict(fallback_models or {}),
    )


def _patch_build(monkeypatch, adapters: dict):
    import app.ai.router as router

    monkeypatch.setattr(router, "build_provider", lambda name, **kw: adapters.get(name))


async def test_empty_model_auto_selects_first_live_model(monkeypatch):
    """(a) Empty model + configured provider still generates."""
    gemini = _FakeAdapter(models=["gemini-2.0-flash", "gemini-1.5-pro"])
    _patch_build(monkeypatch, {"gemini": gemini})
    outcome = await call_with_routing(
        _route(), system_prompt="s", user_prompt="u",
    )
    assert outcome.provider == "gemini"
    assert outcome.model == "gemini-2.0-flash"
    assert outcome.used_fallback is False
    assert gemini.list_calls == 1
    assert gemini.generate_calls == ["gemini-2.0-flash"]


async def test_no_key_anywhere_raises_not_configured(monkeypatch):
    """(b) No key anywhere still raises the not-configured error, no crash."""
    adapters = {name: _FakeAdapter(configured=False)
                for name in ("gemini", "groq", "nvidia", "openrouter")}
    _patch_build(monkeypatch, adapters)
    with pytest.raises(ProviderNotConfigured) as excinfo:
        await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert excinfo.value.code is AIErrorCode.not_configured
    assert all(a.list_calls == 0 for a in adapters.values())


async def test_explicit_model_used_as_is_without_listing(monkeypatch):
    """(c) An explicitly selected model is used; list_models is never called."""
    gemini = _FakeAdapter(
        models=["gemini-2.0-flash"],
        list_error=AIError(AIErrorCode.network_error, "must not be called"),
    )
    _patch_build(monkeypatch, {"gemini": gemini})
    outcome = await call_with_routing(
        _route(model="my-chosen-model"), system_prompt="s", user_prompt="u",
    )
    assert outcome.provider == "gemini"
    assert outcome.model == "my-chosen-model"
    assert gemini.list_calls == 0
    assert gemini.generate_calls == ["my-chosen-model"]


async def test_fallback_auto_selects_when_primary_list_is_empty(monkeypatch):
    """Empty primary list falls through to a fallback provider's live list."""
    gemini = _FakeAdapter(models=[])
    groq = _FakeAdapter(models=["llama-3.3-70b-versatile"])
    _patch_build(monkeypatch, {"gemini": gemini, "groq": groq})
    outcome = await call_with_routing(
        _route(), system_prompt="s", user_prompt="u",
    )
    assert outcome.provider == "groq"
    assert outcome.model == "llama-3.3-70b-versatile"
    assert outcome.used_fallback is True


async def test_list_failure_keeps_not_configured_error(monkeypatch):
    """A failing model list degrades to the old error path, never a crash."""
    gemini = _FakeAdapter(
        list_error=AIError(AIErrorCode.network_error, "provider unreachable"),
    )
    groq = _FakeAdapter(configured=False)
    _patch_build(monkeypatch, {"gemini": gemini, "groq": groq})
    with pytest.raises(ProviderNotConfigured) as excinfo:
        await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert excinfo.value.code is AIErrorCode.not_configured
    assert gemini.generate_calls == []
