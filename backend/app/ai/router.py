"""Provider registry, task routing, retry and fallback.

AI_PROVIDERS.md. Routing is configured per task; the task key is the agent type,
so each agent can use a different provider/model. Secrets are read from the
environment at call time and never stored in `ai_provider_config`, which holds
only the env var name.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, select

from app.ai.base import TERMINAL_ERRORS, AIError, AIErrorCode, AIProvider, AIResponse, HealthResult
from app.ai.gemini import GeminiProvider
from app.ai.openai_compat import GroqProvider, NvidiaProvider, OpenRouterProvider
from app.config import PROVIDER_KEY_ENV, settings
from app.enums import AgentType
from app.models import AIProviderConfig

log = logging.getLogger("verity.ai")

PROVIDER_CLASSES: dict[str, type[AIProvider]] = {
    "gemini": GeminiProvider,
    "nvidia": NvidiaProvider,
    "groq": GroqProvider,
    "openrouter": OpenRouterProvider,
}

PROVIDER_NAMES = tuple(PROVIDER_CLASSES)

# Starting routes. Models are left empty on purpose: the user picks from the
# live /models list, so no model id is pinned in code (AI_PROVIDERS.md).
DEFAULT_ROUTES: dict[str, dict[str, Any]] = {
    task.value: {
        "provider": "gemini",
        "model": "",
        "fallback_order": ["groq", "nvidia", "openrouter"],
        "settings": {"temperature": 0.2, "max_output_tokens": 8192, "timeout_s": 90,
                     "max_retries": 2, "fallback_models": {}},
    }
    for task in AgentType
}


@dataclass(slots=True)
class ResolvedRoute:
    task_type: str
    provider: str
    model: str
    fallback_order: list[str]
    temperature: float | None
    max_output_tokens: int | None
    timeout_s: float
    max_retries: int
    enabled: bool
    # A fallback provider needs its own model id: {"groq": "...", "nvidia": "..."}.
    fallback_models: dict[str, str]


class ProviderNotConfigured(AIError):
    def __init__(self, task_type: str, tried: list[str]):
        super().__init__(
            AIErrorCode.not_configured,
            "No AI provider is configured for this task. Add a provider API key to the "
            "server environment and select a model under AI Providers. Manual QA features "
            "work without a provider.",
            provider=",".join(tried),
        )


def build_provider(name: str, *, settings_blob: dict[str, Any] | None = None) -> AIProvider | None:
    """Instantiate an adapter, reading its key from the environment."""
    cls = PROVIDER_CLASSES.get(name)
    if cls is None:
        return None
    blob = settings_blob or {}
    return cls(
        settings.provider_key(name),
        base_url=blob.get("base_url"),
        settings=blob,
    )


def seed_routes(session: Session) -> int:
    """Insert any missing task route. Never overwrites a user's choices."""
    existing = {c.task_type for c in session.exec(select(AIProviderConfig)).all()}
    added = 0
    for task_type, spec in DEFAULT_ROUTES.items():
        if task_type in existing:
            continue
        session.add(AIProviderConfig(
            task_type=task_type,
            provider=spec["provider"],
            model=spec["model"],
            fallback_order=list(spec["fallback_order"]),
            secret_reference=PROVIDER_KEY_ENV.get(spec["provider"], ""),
            settings=dict(spec["settings"]),
        ))
        added += 1
    if added:
        session.commit()
    return added


def resolve_route(session: Session, task_type: str) -> ResolvedRoute:
    row = session.exec(
        select(AIProviderConfig).where(AIProviderConfig.task_type == task_type)
    ).first()
    spec = DEFAULT_ROUTES.get(task_type, next(iter(DEFAULT_ROUTES.values())))
    if row is None:
        blob = spec["settings"]
        return ResolvedRoute(
            task_type=task_type, provider=spec["provider"], model=spec["model"],
            fallback_order=list(spec["fallback_order"]),
            temperature=blob.get("temperature"), max_output_tokens=blob.get("max_output_tokens"),
            timeout_s=float(blob.get("timeout_s", settings.ai_timeout_s)),
            max_retries=int(blob.get("max_retries", settings.ai_max_retries)),
            enabled=True,
            fallback_models=dict(blob.get("fallback_models") or {}),
        )
    blob = row.settings or {}
    return ResolvedRoute(
        task_type=task_type,
        provider=row.provider,
        model=row.model,
        fallback_order=list(row.fallback_order or []),
        temperature=blob.get("temperature"),
        max_output_tokens=blob.get("max_output_tokens"),
        timeout_s=float(blob.get("timeout_s", settings.ai_timeout_s)),
        max_retries=int(blob.get("max_retries", settings.ai_max_retries)),
        enabled=row.enabled,
        fallback_models=dict(blob.get("fallback_models") or {}),
    )


def provider_status(session: Session) -> list[dict[str, Any]]:
    """Masked provider state for the settings screen. Never returns a key."""
    from app.redaction import mask_key

    rows = {c.task_type: c for c in session.exec(select(AIProviderConfig)).all()}
    out = []
    for name in PROVIDER_NAMES:
        key = settings.provider_key(name)
        used_for = sorted(t for t, c in rows.items() if c.provider == name and c.enabled)
        health = next(
            (c for c in rows.values() if c.provider == name and c.last_health_at), None
        )
        out.append({
            "provider": name,
            "configured": bool(key),
            # Enough to tell two keys apart, never enough to use one.
            "key_hint": mask_key(key),
            "key_env_var": PROVIDER_KEY_ENV[name],
            "used_for_tasks": used_for,
            "last_health_status": health.last_health_status if health else "unknown",
            "last_health_message": health.last_health_message if health else "",
            "last_health_at": health.last_health_at if health else None,
        })
    return out


async def health_check(provider: str) -> HealthResult:
    adapter = build_provider(provider)
    if adapter is None:
        return HealthResult(False, f"Unknown provider '{provider}'.", provider)
    return await adapter.health_check()


async def list_models(provider: str) -> list[str]:
    adapter = build_provider(provider)
    if adapter is None:
        raise AIError(AIErrorCode.invalid_request, f"Unknown provider '{provider}'.",
                      provider=provider)
    if not adapter.configured:
        raise AIError(AIErrorCode.not_configured,
                      f"No API key is configured for {provider}.", provider=provider)
    return await adapter.list_models()


# Ranked substrings a usable chat model should contain, per provider. Each
# entry is a set of substrings that must ALL match (case-insensitive) against
# a model id from the provider's live list. gemini-2.5-flash and
# openai/gpt-oss-120b are first because they proved usable for structured
# test design; gpt-oss-120b generated cases live on Dec 4, 2026.
_MODEL_PREFERENCES: dict[str, tuple[tuple[str, ...], ...]] = {
    "gemini": (("gemini-2.5-flash",), ("gemini-2.5-pro",)),
    "groq": (("openai/gpt-oss-120b",), ("openai/gpt-oss-20b",)),
    "nvidia": (("llama-3.1", "instruct"), ("kimi",)),
}

# Substrings that mark a model as almost certainly not a usable chat model
# for structured generation (audio, embeddings, guard/detector, image, TTS,
# code-only, preview builds). Used only when no preference matched.
_NON_CHAT_MARKERS = (
    "whisper", "embedding", "guard", "image", "tts", "starcoder",
    "antigravity", "preview", "detector", "rerank", "code",
)


async def _auto_select_model(adapter: AIProvider, name: str) -> str | None:
    """Pick a usable model from the provider's live list when none was chosen.

    Routes are re-seeded with an empty model after every server restart (the
    database is ephemeral), so a configured provider would otherwise refuse
    every call until someone re-picks a model by hand.

    The first model of a live list is often unusable for structured test
    design — a preview/antigravity build, an audio or embedding model, a code
    model — so the choice is preference-ordered, not models[0]: first a
    per-provider ranked list of substrings (each entry must match in full),
    then the first model that is not obviously non-chat, and only as a last
    resort the first model of the list. Preferences are fallbacks, never a
    pinned id: the live list still decides what exists.
    """
    try:
        models = await adapter.list_models()
    except Exception as exc:  # noqa: BLE001 - any list failure means no auto-select
        log.warning("ai auto-select: could not list %s models: %s", name, exc)
        return None
    if not models:
        log.warning("ai auto-select: %s returned no models", name)
        return None
    lowered = [(model, model.lower()) for model in models]
    for wanted in _MODEL_PREFERENCES.get(name, ()):
        for model, low in lowered:
            if all(part in low for part in wanted):
                return model
    for model, low in lowered:
        if not any(marker in low for marker in _NON_CHAT_MARKERS):
            return model
    log.warning(
        "ai auto-select: every %s model looks non-chat; using %s as a last resort",
        name, models[0],
    )
    return models[0]


@dataclass(slots=True)
class CallOutcome:
    response: AIResponse
    provider: str
    model: str
    attempts: int
    used_fallback: bool


async def call_with_routing(
    route: ResolvedRoute,
    *,
    system_prompt: str,
    user_prompt: str,
    schema: dict[str, Any] | None = None,
) -> CallOutcome:
    """Try the primary provider, then configured fallbacks.

    Retries only transient failures, and never retries a credential, quota or
    invalid-request error, which cannot succeed without human action.
    """
    if not route.enabled:
        raise AIError(AIErrorCode.not_configured,
                      f"AI is disabled for task '{route.task_type}'.")

    chain = [route.provider, *[p for p in route.fallback_order if p != route.provider]]
    tried: list[str] = []
    attempts = 0
    last_error: AIError | None = None

    for index, name in enumerate(chain):
        adapter = build_provider(name)
        if adapter is None:
            continue
        tried.append(name)
        if not adapter.configured:
            last_error = AIError(AIErrorCode.not_configured,
                                 f"No API key is configured for {name}.", provider=name)
            continue

        model = route.model if index == 0 else route.fallback_models.get(name, "")
        if not model:
            # No model was ever picked (the usual state after a restart, when
            # routes are re-seeded with an empty model): auto-select a usable
            # model from this configured provider's live list instead of
            # failing. A list failure or an empty list keeps the old error.
            model = await _auto_select_model(adapter, name) or ""
        if not model:
            last_error = AIError(
                AIErrorCode.not_configured,
                f"No model is selected for {name}. Choose one under AI Providers.",
                provider=name,
            )
            continue

        for attempt in range(1, route.max_retries + 2):
            attempts += 1
            try:
                if schema is None:
                    response = await adapter.generate_text(
                        system_prompt=system_prompt, user_prompt=user_prompt, model=model,
                        timeout=route.timeout_s, max_output_tokens=route.max_output_tokens,
                        temperature=route.temperature,
                    )
                else:
                    response = await adapter.generate_structured(
                        system_prompt=system_prompt, user_prompt=user_prompt, schema=schema,
                        model=model, timeout=route.timeout_s,
                        max_output_tokens=route.max_output_tokens,
                        temperature=route.temperature,
                    )
                return CallOutcome(response, name, model, attempts, used_fallback=index > 0)
            except AIError as exc:
                last_error = exc
                if exc.code in TERMINAL_ERRORS:
                    # Terminal failures used to fall through silently: no
                    # "ai call failed" line at all, so a dead primary looked
                    # like it was never tried (live, Dec 4: Gemini's
                    # schema-retry failure left no failure line before Groq
                    # was attempted). Log it before moving on.
                    log.warning(
                        "ai call failed (%s attempt %d): %s; not retrying (terminal)",
                        name, attempt, exc.code,
                    )
                    break  # move to the next provider, do not retry this one
                if attempt > route.max_retries:
                    log.warning(
                        "ai call failed (%s attempt %d): %s; no more retries",
                        name, attempt, exc.code,
                    )
                    break
                delay = exc.retry_after_s if exc.retry_after_s else min(2.0 ** attempt, 20.0)
                log.warning(
                    "ai call failed (%s attempt %d): %s; retrying in %.1fs",
                    name, attempt, exc.code, delay,
                )
                await asyncio.sleep(delay)

    if last_error is not None:
        if last_error.code is AIErrorCode.not_configured:
            raise ProviderNotConfigured(route.task_type, tried)
        raise last_error
    raise ProviderNotConfigured(route.task_type, tried)
