"""Provider presence: one source of truth, and generation on a fresh DB.

Regression tests for the recurring "Generation needs an AI provider key"
complaint (Dec 4, 2026). The live failure was a stale Vercel frontend, but
these tests lock the contract the UI depends on so a backend regression can
never produce the same symptom again:

- GET /settings/ai-providers and GET /health must always agree about which
  providers have keys. Both read the server environment at call time through
  Settings.provider_key; neither reads the database, so a wiped/empty DB
  cannot change the answer.
- No key value may ever appear in an API response (masked presence only).
- Generation must succeed on a fresh database with keys present and no model
  selected (routes are re-seeded with an empty model after every wipe).

No external HTTP is made: the provider adapter is faked and build_provider
is patched, exactly as in test_ai_routing.py. The dummy key values below are
not real credentials.
"""

from __future__ import annotations

import json

from app.ai.base import AIResponse

_DUMMY_KEYS = {
    "GEMINI_API_KEY": "dummy-gemini-key-for-tests-only",
    "NVIDIA_API_KEY": "dummy-nvidia-key-for-tests-only",
    "GROQ_API_KEY": "dummy-groq-key-for-tests-only",
}
_ALL_KEY_ENV = list(_DUMMY_KEYS) + ["OPENROUTER_API_KEY"]


def _set_keys(monkeypatch, keys: dict[str, str]) -> None:
    for env_name in _ALL_KEY_ENV:
        monkeypatch.delenv(env_name, raising=False)
    for env_name, value in keys.items():
        monkeypatch.setenv(env_name, value)


def _presence(client) -> dict[str, bool]:
    body = client.get("/api/v1/settings/ai-providers")
    assert body.status_code == 200, body.text
    return {p["provider"]: p["key_present"] for p in body.json()["providers"]}


def test_settings_and_health_agree_when_keys_present(client, monkeypatch):
    _set_keys(monkeypatch, _DUMMY_KEYS)
    presence = _presence(client)
    assert presence == {
        "gemini": True, "nvidia": True, "groq": True, "openrouter": False,
    }
    health = client.get("/health")
    assert health.status_code == 200
    configured = health.json()["providers_configured"]
    assert configured == [name for name, on in presence.items() if on]
    # Masked presence only: no dummy value may leak into any response.
    blob = client.get("/api/v1/settings/ai-providers").text
    for value in _DUMMY_KEYS.values():
        assert value not in blob


def test_settings_and_health_agree_when_no_keys(client, monkeypatch):
    _set_keys(monkeypatch, {})
    assert _presence(client) == {
        "gemini": False, "nvidia": False, "groq": False, "openrouter": False,
    }
    assert client.get("/health").json()["providers_configured"] == []


class _FakeAdapter:
    """Configured adapter with one usable model and a valid test-design reply."""

    configured = True

    def __init__(self) -> None:
        self.list_calls = 0

    async def list_models(self, *, timeout: float = 20.0) -> list[str]:
        self.list_calls += 1
        return ["gemini-2.5-flash"]

    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict, model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse:
        payload = {
            "test_cases": [{
                "title": "Homepage shows product prices",
                "description": "Prices are visible on the homepage product grid.",
                "type": "functional",
                "priority": "medium",
                "risk": "medium",
                "steps": [{
                    "action": "assert_visible",
                    "target": "product grid",
                    "expected": "Prices are visible",
                }],
                "expected_results": ["Prices are visible for each product."],
                "estimated_duration_s": 30,
            }],
            "notes": "fake adapter reply",
        }
        return AIResponse(text=json.dumps(payload), model=model, provider="fake")


def test_generate_succeeds_on_fresh_db_with_keys_and_no_model(client, monkeypatch):
    """Fresh DB (routes seeded with an empty model) + keys + no model picked."""
    _set_keys(monkeypatch, _DUMMY_KEYS)
    import app.ai.router as router

    fake = _FakeAdapter()
    monkeypatch.setattr(router, "build_provider", lambda name, **kw: fake)

    project = client.post("/api/v1/projects", json={"name": "Fresh", "description": "d"})
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]

    req = client.post(f"/api/v1/projects/{project_id}/requirements", json={
        "title": "Homepage shows product prices",
        "description": "Prices must be visible on the homepage product grid.",
        "acceptance_criteria": [{"criterion": "Prices are visible on the grid"}],
    })
    assert req.status_code == 201, req.text
    req_id = req.json()["id"]

    approved = client.post(
        f"/api/v1/requirements/{req_id}/approve", params={"project_id": project_id})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    # Force the exact post-wipe state: the test_designer route carries no
    # model, as seed_routes leaves it after every database wipe.
    reset = client.put("/api/v1/settings/ai-providers/test_designer", json={
        "model": "", "enabled": True, "fallback_order": ["groq", "nvidia", "openrouter"],
    })
    assert reset.status_code == 200, reset.text
    assert reset.json()["model"] == ""

    # No model is selected anywhere: routes carry model "" after a DB wipe.
    generated = client.post(
        f"/api/v1/projects/{project_id}/test-cases/generate",
        json={"requirement_ids": [req_id], "max_cases": 3, "notes": ""},
    )
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["created"] == 1
    assert body["test_cases"][0]["title"] == "Homepage shows product prices"
    assert body["test_cases"][0]["generated_by_agent"] is True
    assert fake.list_calls >= 1, "auto-select must consult the live model list"
