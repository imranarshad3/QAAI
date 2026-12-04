"""AI routing: auto-select a model when none was picked.

Regression tests for the generation failure after a server restart: routes are
re-seeded with an empty model (the database is ephemeral), so generation failed
with "No model is selected" even though provider keys were configured. The
router now auto-selects a usable model from a configured provider's live list.
No external HTTP is made: adapters are faked and build_provider is patched.
"""

from __future__ import annotations

import logging

import pytest

from app.ai.base import AIError, AIErrorCode, AIResponse
from app.ai.router import ProviderNotConfigured, ResolvedRoute, call_with_routing


class _FakeAdapter:
    """Minimal adapter stand-in: configurable key, model list, generate."""

    def __init__(self, *, configured: bool = True, models: list[str] | None = None,
                 list_error: Exception | None = None,
                 generate_error: AIError | None = None):
        self._configured = configured
        self._models = list(models or [])
        self._list_error = list_error
        self._generate_error = generate_error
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
        if self._generate_error is not None:
            raise self._generate_error
        self.generate_calls.append(model)
        return AIResponse(text="ok", model=model, provider="fake")

    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict, model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse:
        if self._generate_error is not None:
            raise self._generate_error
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


async def test_auto_select_prefers_gemini_flash_over_antigravity(monkeypatch):
    """(a) Live Dec 4: Gemini's list starts with an antigravity preview model.

    Auto-select must skip it and pick gemini-2.5-flash, not models[0].
    """
    gemini = _FakeAdapter(models=[
        "antigravity-preview-1.0", "gemini-2.0-flash",
        "gemini-2.5-flash", "gemini-2.5-pro",
    ])
    _patch_build(monkeypatch, {"gemini": gemini})
    outcome = await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert outcome.provider == "gemini"
    assert outcome.model == "gemini-2.5-flash"
    assert gemini.generate_calls == ["gemini-2.5-flash"]


async def test_auto_select_prefers_gpt_oss_120b_over_allam(monkeypatch):
    """(b) Live Dec 4: Groq's list starts with allam-2-7b (MODEL_UNAVAILABLE).

    Auto-select must pick openai/gpt-oss-120b, which proved usable live.
    """
    gemini = _FakeAdapter(configured=False)
    groq = _FakeAdapter(models=[
        "allam-2-7b", "llama-3.3-70b-versatile",
        "openai/gpt-oss-120b", "openai/gpt-oss-20b",
    ])
    _patch_build(monkeypatch, {"gemini": gemini, "groq": groq})
    outcome = await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert outcome.provider == "groq"
    assert outcome.model == "openai/gpt-oss-120b"
    assert outcome.used_fallback is True
    assert groq.generate_calls == ["openai/gpt-oss-120b"]


async def test_auto_select_skips_non_chat_models_without_preference_match(monkeypatch):
    """(c) No preference matches: audio/embedding models are skipped."""
    gemini = _FakeAdapter(models=[
        "whisper-large-v3", "text-embedding-004", "gemini-2.0-flash",
    ])
    _patch_build(monkeypatch, {"gemini": gemini})
    outcome = await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert outcome.model == "gemini-2.0-flash"


async def test_auto_select_last_resort_is_first_model_when_all_non_chat(monkeypatch):
    """When every model looks non-chat, models[0] is still used, not an error."""
    gemini = _FakeAdapter(models=["whisper-large-v3", "text-embedding-004"])
    _patch_build(monkeypatch, {"gemini": gemini})
    outcome = await call_with_routing(_route(), system_prompt="s", user_prompt="u")
    assert outcome.model == "whisper-large-v3"


async def test_explicit_fallback_model_used_without_listing(monkeypatch):
    """(d) An explicitly chosen fallback model also bypasses list_models."""
    gemini = _FakeAdapter(configured=False)
    groq = _FakeAdapter(
        list_error=AIError(AIErrorCode.network_error, "must not be called"),
    )
    _patch_build(monkeypatch, {"gemini": gemini, "groq": groq})
    outcome = await call_with_routing(
        _route(fallback_models={"groq": "my-groq-model"}),
        system_prompt="s", user_prompt="u",
    )
    assert outcome.provider == "groq"
    assert outcome.model == "my-groq-model"
    assert groq.list_calls == 0
    assert groq.generate_calls == ["my-groq-model"]


async def test_terminal_failure_is_logged_and_falls_through(monkeypatch, caplog):
    """Gemini's schema-retry failure (terminal) used to fall through silently.

    Live Dec 4: after the "rejected responseJsonSchema" warning there was no
    "ai call failed (gemini...)" line before Groq was attempted. A terminal
    failure must now be logged and the next provider still tried.
    """
    caplog.set_level(logging.WARNING, logger="verity.ai")
    gemini = _FakeAdapter(
        models=["gemini-2.5-flash"],
        generate_error=AIError(
            AIErrorCode.invalid_request, "gemini: bad request", provider="gemini"),
    )
    groq = _FakeAdapter(models=["openai/gpt-oss-120b"])
    _patch_build(monkeypatch, {"gemini": gemini, "groq": groq})
    outcome = await call_with_routing(
        _route(), system_prompt="s", user_prompt="u", schema={"type": "object"},
    )
    assert outcome.provider == "groq"
    assert outcome.model == "openai/gpt-oss-120b"
    assert "ai call failed (gemini attempt 1)" in caplog.text
    assert "not retrying (terminal)" in caplog.text
