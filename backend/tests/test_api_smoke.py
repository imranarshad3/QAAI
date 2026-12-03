"""End-to-end API checks.

These exist mainly to prove writes are committed and the safety gates hold:
a browser run is refused on an unauthorized environment, a baseline is not
current until approved, and no provider secret is ever returned.
"""

from __future__ import annotations


def _project(client) -> str:
    r = client.post("/api/v1/projects", json={"name": "Smoke", "description": "d"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_project_write_is_persisted(client):
    project_id = _project(client)
    # A second request must see the row: proves the request session committed.
    listing = client.get("/api/v1/projects").json()
    assert any(p["id"] == project_id for p in listing)
    assert client.get(f"/api/v1/projects/{project_id}").status_code == 200


def test_run_refused_until_environment_authorized(client):
    project_id = _project(client)
    env = client.post(f"/api/v1/projects/{project_id}/environments", json={
        "name": "local", "base_url": "http://localhost:3000",
        "environment_type": "local", "allowed_hosts": ["localhost"],
    })
    assert env.status_code == 201, env.text
    env_id = env.json()["id"]

    case = client.post(f"/api/v1/projects/{project_id}/test-cases", json={
        "title": "Open home", "steps": [
            {"action": "navigate", "target": "/", "expected": "home loads"}
        ],
        "automation_status": "automated",
    })
    assert case.status_code == 201, case.text
    case_id = case.json()["id"]

    blocked = client.post(f"/api/v1/projects/{project_id}/runs", json={
        "environment_id": env_id, "test_case_ids": [case_id],
    })
    assert blocked.status_code == 403, blocked.text

    ok = client.post(
        f"/api/v1/environments/{env_id}/authorize",
        params={"project_id": project_id},
        json={"confirmed": True, "statement": "I own this environment."},
    )
    assert ok.status_code == 200, ok.text
    assert client.get(f"/api/v1/projects/{project_id}/environments").json()[0][
        "authorization_confirmed_at"] is not None


def test_baseline_is_not_current_until_approved(client, data_dir):
    project_id = _project(client)
    env_id = client.post(f"/api/v1/projects/{project_id}/environments", json={
        "name": "staging", "base_url": "https://staging.example.com",
        "environment_type": "staging", "allowed_hosts": ["staging.example.com"],
    }).json()["id"]

    # An artifact row needs a real file behind it.
    from PIL import Image

    from app.db import session_scope
    from app.enums import ArtifactType
    from app.services.artifact_store import save_artifact

    path = data_dir / "artifacts" / "baseline.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), "white").save(path)
    with session_scope() as session:
        artifact_id = save_artifact(
            session, path, project_id=project_id,
            artifact_type=ArtifactType.screenshot, label="home",
        ).id

    created = client.post("/api/v1/visual-baselines", json={
        "project_id": project_id, "environment_id": env_id,
        "route": "/", "artifact_id": artifact_id,
    })
    assert created.status_code == 201, created.text
    baseline = created.json()["baseline"]
    assert baseline["is_approved"] is False and baseline["is_current"] is False

    # Comparing against an unapproved baseline is refused.
    refused = client.post("/api/v1/visual-comparisons", json={
        "project_id": project_id, "baseline_id": baseline["id"],
        "current_artifact_id": artifact_id,
    })
    assert refused.status_code == 422, refused.text

    assert client.post(
        f"/api/v1/visual-baselines/{baseline['id']}/approve",
        params={"project_id": project_id}, json={"confirmed": False},
    ).status_code == 422

    approved = client.post(
        f"/api/v1/visual-baselines/{baseline['id']}/approve",
        params={"project_id": project_id}, json={"confirmed": True},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["baseline"]["is_current"] is True

    compared = client.post("/api/v1/visual-comparisons", json={
        "project_id": project_id, "baseline_id": baseline["id"],
        "current_artifact_id": artifact_id,
    })
    assert compared.status_code == 201, compared.text
    assert compared.json()["comparison"]["result"] == "match"


def test_provider_settings_never_return_a_key(client):
    body = client.get("/api/v1/settings/ai-providers").json()
    assert body["routes"], "task routes should be seeded"
    blob = str(body)
    assert "api_key" not in blob
    for provider in body["providers"]:
        assert set(provider) == {"provider", "key_env_var", "key_present", "key_masked"}
        assert "•" in provider["key_masked"] or provider["key_masked"] == ""


def test_fix_prompts_work_without_a_provider(client):
    project_id = _project(client)
    finding = client.post(f"/api/v1/projects/{project_id}/findings", json={
        "title": "Login button does nothing",
        "description": "Clicking Sign in has no effect.",
        "severity": "major",
        "expected_result": "User is signed in",
        "actual_result": "Nothing happens",
    })
    assert finding.status_code == 201, finding.text
    finding_id = finding.json()["id"]

    prompts = client.post(
        f"/api/v1/findings/{finding_id}/generate-fix-prompt",
        params={"project_id": project_id}, json={"use_ai": False},
    )
    assert prompts.status_code == 200, prompts.text
    payload = prompts.json()
    assert payload["source"] == "template"
    assert payload["claude_code_prompt"] and payload["chatgpt_prompt"]


def test_report_export_formats(client):
    project_id = _project(client)
    created = client.post(f"/api/v1/projects/{project_id}/reports",
                          json={"title": "Smoke report", "use_ai": False})
    assert created.status_code == 201, created.text
    report_id = created.json()["id"]
    for fmt, marker in (("html", "<html"), ("md", "#"), ("json", "{")):
        r = client.get(f"/api/v1/reports/{report_id}/export",
                       params={"project_id": project_id, "format": fmt})
        assert r.status_code == 200, r.text
        assert marker in r.text
    bad = client.get(f"/api/v1/reports/{report_id}/export",
                     params={"project_id": project_id, "format": "exe"})
    assert bad.status_code == 422


def test_analytics_reports_real_counts(client):
    """The dashboard endpoint must answer for an empty project, not crash."""
    project = client.post("/api/v1/projects", json={"name": "Analytics"}).json()
    body = client.get(f"/api/v1/projects/{project['id']}/analytics", params={"days": 7})
    assert body.status_code == 200, body.text
    payload = body.json()
    assert payload["coverage"]["coverage_percentage"] is None  # no requirements yet
    assert payload["runs"] == {
        "runs_total": 0, "results_total": 0, "by_status": {},
        "pass_rate": None, "daily": [], "recent": [],
    }


def test_manual_run_records_results_without_a_browser(client):
    """Manual execution must work with no authorization and no worker."""
    project = client.post("/api/v1/projects", json={"name": "Manual"}).json()
    env = client.post(
        f"/api/v1/projects/{project['id']}/environments",
        json={"name": "Local", "base_url": "http://localhost:3000"},
    ).json()
    case = client.post(
        f"/api/v1/projects/{project['id']}/test-cases",
        json={"title": "Login works", "steps": [{"action": "open login page"}]},
    ).json()

    created = client.post(
        f"/api/v1/projects/{project['id']}/manual-runs",
        json={
            "environment_id": env["id"],
            "build_reference": "local-dev",
            "results": [
                {"test_case_id": case["id"], "status": "failed",
                 "actual_result": "The form rejected a valid password."}
            ],
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["run"]["id"]

    results = client.get(
        f"/api/v1/runs/{run_id}/results", params={"project_id": project["id"]}
    ).json()
    assert len(results) == 1
    assert results[0]["result"]["entered_manually"] is True
    assert results[0]["result"]["status"] == "failed"


def test_every_provider_adapter_can_be_built():
    """Regression: default_base_url reads self.settings, so settings must be set first."""
    from app.ai.router import PROVIDER_NAMES, build_provider

    for name in PROVIDER_NAMES:
        provider = build_provider(name)
        assert provider is not None
        assert provider.base_url.startswith("https://")
        assert provider.configured is bool(provider._api_key)

    # A route may override the endpoint; the override must win.
    from app.ai.openai_compat import GroqProvider

    assert GroqProvider(None, settings={"base_url": "https://example.test/v1/"}).base_url == \
        "https://example.test/v1"
