"""Provider routing, model discovery, agent catalogue and workspace settings.

No endpoint here accepts or returns a secret. Keys are read from the server
environment at call time; responses report only whether a key is present
(API_SPECIFICATION.md: never return secret values, use masked status only).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from sqlmodel import select

from app.ai.agents import agent_catalogue
from app.ai.base import AIError
from app.ai.router import PROVIDER_NAMES, build_provider, seed_routes
from app.api.deps import ActorDep, SessionDep
from app.api.schemas import ProviderConfigIn, SettingIn
from app.audit import record
from app.config import PROVIDER_KEY_ENV, get_settings
from app.enums import AgentType
from app.errors import NotFound, ValidationFailed
from app.models import AIProviderConfig, WorkspaceSetting

router = APIRouter(tags=["settings"])


def _provider_status(name: str) -> dict[str, Any]:
    """Presence, not value. The env var name is safe to show; the key is not."""
    key = get_settings().provider_key(name)
    return {
        "provider": name,
        "key_env_var": PROVIDER_KEY_ENV.get(name, ""),
        "key_present": bool(key),
        "key_masked": (f"{'•' * 8}{key[-4:]}" if len(key) > 8 else "••••••••") if key else "",
    }


@router.get("/settings/ai-providers")
def get_providers(session: SessionDep) -> dict[str, Any]:
    seed_routes(session)
    routes = list(session.exec(select(AIProviderConfig).order_by(AIProviderConfig.task_type)).all())  # type: ignore[arg-type]
    return {
        "providers": [_provider_status(name) for name in PROVIDER_NAMES],
        "routes": [
            {
                "task_type": r.task_type, "provider": r.provider, "model": r.model,
                "enabled": r.enabled, "fallback_order": r.fallback_order,
                "secret_reference": r.secret_reference,
                "settings": {k: v for k, v in (r.settings or {}).items() if k != "api_key"},
                "last_health_status": r.last_health_status,
                "last_health_message": r.last_health_message,
                "last_health_at": r.last_health_at,
            }
            for r in routes
        ],
        "note": "API keys are read from the server environment and are never stored here "
                "or returned by the API. Manual QA features work without any provider.",
    }


@router.put("/settings/ai-providers/{task_type}")
def put_route(task_type: str, body: ProviderConfigIn, session: SessionDep,
              actor: ActorDep, provider: str | None = None) -> dict[str, Any]:
    """Change which provider and model serve one agent task."""
    if task_type not in {t.value for t in AgentType}:
        raise ValidationFailed(f"Unknown task type '{task_type}'.")
    target = provider or ""
    if target and target not in PROVIDER_NAMES:
        raise ValidationFailed(
            f"Unknown provider '{target}'. Available: {', '.join(PROVIDER_NAMES)}."
        )
    for name in body.fallback_order:
        if name not in PROVIDER_NAMES:
            raise ValidationFailed(f"Unknown fallback provider '{name}'.")

    seed_routes(session)
    row = session.exec(
        select(AIProviderConfig).where(AIProviderConfig.task_type == task_type)
    ).first()
    if row is None:
        raise NotFound("Provider route", task_type)

    if target:
        row.provider = target
        row.secret_reference = PROVIDER_KEY_ENV.get(target, "")
    row.model = body.model
    row.enabled = body.enabled
    if body.fallback_order:
        row.fallback_order = list(body.fallback_order)
    blob = dict(row.settings or {})
    blob.update({k: v for k, v in body.extra.items() if k not in ("api_key", "key")})
    if body.base_url:
        blob["base_url"] = body.base_url
    row.settings = blob
    row.updated_at = datetime.now().astimezone()
    session.add(row)
    record(session, "settings.provider_route_updated", resource_type="ai_provider_config",
           resource_id=row.id, actor_id=actor,
           metadata={"task_type": task_type, "provider": row.provider, "model": row.model})
    return {"task_type": row.task_type, "provider": row.provider, "model": row.model,
            "enabled": row.enabled, "fallback_order": row.fallback_order,
            "note": "Routing saved. No key was accepted or stored."}


@router.post("/settings/ai-providers/{provider}/test")
async def test_provider(provider: str, session: SessionDep, actor: ActorDep) -> dict[str, Any]:
    """Live reachability check. Reports a status, never the key."""
    adapter = build_provider(provider)
    if adapter is None:
        raise ValidationFailed(
            f"Unknown provider '{provider}'. Available: {', '.join(PROVIDER_NAMES)}."
        )
    status = _provider_status(provider)
    if not status["key_present"]:
        return {
            **status, "ok": False,
            "message": f"No API key found. Set {status['key_env_var']} in the server "
                       "environment, then restart the API.",
        }
    try:
        health = await adapter.health_check()
        ok, message, models = health.ok, health.message, health.models_available
    except AIError as exc:
        ok, message, models = False, str(exc), None
    except Exception as exc:  # noqa: BLE001 - a provider outage is not a server error
        ok, message, models = False, f"{type(exc).__name__}: network or provider error", None

    for row in session.exec(
        select(AIProviderConfig).where(AIProviderConfig.provider == provider)
    ).all():
        row.last_health_status = "ok" if ok else "error"
        row.last_health_message = message[:500]
        row.last_health_at = datetime.now().astimezone()
        session.add(row)
    record(session, "settings.provider_tested", resource_type="provider", resource_id=provider,
           actor_id=actor, metadata={"ok": ok})
    return {**status, "ok": ok, "message": message, "models_available": models}


@router.get("/settings/ai-models")
async def list_models(provider: str) -> dict[str, Any]:
    """Live model list from the provider. Nothing about models is hardcoded."""
    adapter = build_provider(provider)
    if adapter is None:
        raise ValidationFailed(
            f"Unknown provider '{provider}'. Available: {', '.join(PROVIDER_NAMES)}."
        )
    if not adapter.configured:
        return {"provider": provider, "models": [],
                "note": f"No API key found. Set {PROVIDER_KEY_ENV.get(provider, '')} in the "
                        "server environment to list models."}
    try:
        models = await adapter.list_models()
    except AIError as exc:
        return {"provider": provider, "models": [], "note": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"provider": provider, "models": [],
                "note": f"Could not list models ({type(exc).__name__})."}
    return {"provider": provider, "models": models}


@router.get("/settings/agents")
def agents() -> dict[str, Any]:
    return {"agents": agent_catalogue()}


@router.get("/settings/workspace")
def get_workspace(session: SessionDep) -> dict[str, Any]:
    rows = session.exec(select(WorkspaceSetting)).all()
    config = get_settings()
    return {
        "settings": {r.key: r.value for r in rows},
        "runtime": {
            "app_env": config.app_env,
            "demo_mode": bool((next((r.value for r in rows if r.key == "demo_mode"), {}) or {})
                              .get("enabled", False)),
            "providers_configured": [
                name for name in PROVIDER_NAMES if config.provider_key(name)
            ],
        },
    }


@router.put("/settings/workspace/{key}")
def put_workspace(key: str, body: SettingIn, session: SessionDep,
                  actor: ActorDep) -> WorkspaceSetting:
    if any(bad in key.lower() for bad in ("key", "secret", "token", "password")):
        raise ValidationFailed(
            "Credentials are not stored in workspace settings. Put provider keys in the "
            "server environment instead."
        )
    row = session.get(WorkspaceSetting, key)
    if row is None:
        row = WorkspaceSetting(key=key, value=body.value)
    else:
        row.value = body.value
        row.updated_at = datetime.now().astimezone()
    session.add(row)
    record(session, "settings.workspace_updated", resource_type="workspace_setting",
           resource_id=key, actor_id=actor, metadata={"key": key})
    return row
