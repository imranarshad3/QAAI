"""SEO and funnel (Step 0 + Step 1) API checks.

Covers: pure SEO rules, the inspector's new fields, SEO status/connect/sync
without a PageSpeed key, funnel CRUD, and the honest 'No GA4 data yet'
responses. No external HTTP is made: the sync test uses a local URL the
test server itself cannot reach, so it exercises the unreachable-page path.
"""

from __future__ import annotations

import httpx

from app.browser.executor import _INSPECT_JS
from app.services.seo import parse_seo_html, seo_checks


def _project(client) -> str:
    r = client.post("/api/v1/projects", json={"name": "SEO", "description": "d"})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# --- pure rules -----------------------------------------------------------

def test_seo_checks_flag_missing_title_meta_and_h1():
    issues = seo_checks(title="", meta_description="", canonical="",
                        h1_count=0, images_total=2, images_missing_alt=2,
                        status_code=200)
    codes = {i["code"] for i in issues}
    assert {"title_missing", "meta_missing", "no_h1",
            "image_alt_missing"} <= codes
    assert all(i["severity"] in ("critical", "major", "minor") for i in issues)


def test_seo_checks_flag_long_title_and_meta():
    issues = seo_checks(title="x" * 80, meta_description="y" * 200,
                        canonical="https://example.test/", h1_count=1,
                        images_total=0, images_missing_alt=0, status_code=200)
    codes = {i["code"] for i in issues}
    assert {"title_too_long", "meta_too_long"} <= codes
    assert "page_error" not in codes


def test_seo_checks_clean_page_has_no_issues():
    issues = seo_checks(title="A fine title here", meta_description="A " * 30,
                        canonical="https://example.test/", h1_count=1,
                        images_total=1, images_missing_alt=0, status_code=200)
    assert issues == []


def test_parse_seo_html_reads_meta_canonical_h1_and_alt():
    html = """<html><head><title>Shop</title>
    <meta name="description" content="Kids clothes.">
    <link rel="canonical" href="https://example.test/">
    <meta property="og:title" content="Shop OG"></head>
    <body><h1>Welcome</h1><img src="a.png" alt="dress"><img src="b.png"></body></html>"""
    parsed = parse_seo_html(html)
    assert parsed["title"] == "Shop"
    assert parsed["meta_description"] == "Kids clothes."
    assert parsed["canonical"] == "https://example.test/"
    assert parsed["og_title"] == "Shop OG"
    assert parsed["h1_texts"] == ["Welcome"]
    assert parsed["images_total"] == 2
    assert parsed["images_missing_alt"] == 1


def test_inspect_js_collects_seo_fields():
    for field in ("meta_description", "canonical", "og_title", "h1_texts",
                  "images_missing_alt_count"):
        assert field in _INSPECT_JS, field


# --- seo api --------------------------------------------------------------

def test_seo_status_reports_no_psi_key_by_default(client):
    project_id = _project(client)
    r = client.get(f"/api/v1/projects/{project_id}/seo/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["psi_configured"] is False
    assert body["ga4_configured"] is False
    assert {c["source"] for c in body["connections"]} == {
        "pagespeed", "gsc", "ga4", "self_crawl"}


def test_seo_connect_never_accepts_a_key(client):
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/connect", json={
        "source": "pagespeed", "site_url": "https://littlelove.site"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "not_connected"  # no PSI_API_KEY in test env
    # A key smuggled into the body is rejected by the schema (extra=forbid).
    bad = client.post(f"/api/v1/projects/{project_id}/seo/connect", json={
        "source": "pagespeed", "api_key": "secret"})
    assert bad.status_code == 422


def test_seo_sync_without_urls_or_environment_is_rejected(client):
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync", json={})
    assert r.status_code == 422, r.text


def test_seo_sync_records_unreachable_page_and_reports_no_pagespeed(client):
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync", json={
        "urls": ["https://seo-test.invalid/unreachable"]})
    assert r.status_code == 201, r.text
    snap = r.json()
    assert snap["pages_checked"] == 1
    assert snap["pages_with_issues"] == 1
    assert snap["avg_mobile_score"] is None  # no PSI key: no invented score
    assert "PSI_API_KEY" in snap["notes"]

    pages = client.get(
        f"/api/v1/projects/{project_id}/seo/pages",
        params={"snapshot_id": snap["id"]}).json()
    assert len(pages) == 1
    assert any(i["code"] == "page_unreachable" for i in pages[0]["issues"])

    issues = client.get(
        f"/api/v1/projects/{project_id}/seo/issues",
        params={"snapshot_id": snap["id"]}).json()
    assert issues[0]["code"] == "page_unreachable"

    summary = client.get(f"/api/v1/projects/{project_id}/seo/summary").json()
    assert summary["pages_checked"] == 1
    assert summary["issues_total"] == 1
    assert summary["clicks"] == 0  # no GSC data: zero, not an estimate


def test_seo_summary_and_trend_empty_before_any_sync(client):
    project_id = _project(client)
    summary = client.get(f"/api/v1/projects/{project_id}/seo/summary").json()
    assert summary["latest_snapshot"] is None
    assert summary["pages_checked"] == 0
    assert client.get(f"/api/v1/projects/{project_id}/seo/trend").json() == []


# --- funnel api -----------------------------------------------------------

def _funnel_body(**overrides):
    body = {"name": "Purchase funnel", "steps": [
        {"label": "Home", "page_path": "/", "match_type": "exact"},
        {"label": "Product", "page_path": "/products/", "match_type": "prefix"},
        {"label": "Checkout", "page_path": "/checkout", "match_type": "exact"},
    ]}
    body.update(overrides)
    return body


def test_funnel_crud_and_no_ga4_summary(client):
    project_id = _project(client)
    created = client.post(f"/api/v1/projects/{project_id}/funnels",
                          json=_funnel_body())
    assert created.status_code == 201, created.text
    funnel_id = created.json()["id"]
    assert [s["step_no"] for s in created.json()["steps"]] == [1, 2, 3]

    listing = client.get(f"/api/v1/projects/{project_id}/funnels").json()
    assert [f["id"] for f in listing] == [funnel_id]

    updated = client.put(f"/api/v1/funnels/{funnel_id}",
                         params={"project_id": project_id},
                         json={"name": "Renamed funnel"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Renamed funnel"

    summary = client.get(
        f"/api/v1/projects/{project_id}/funnels/{funnel_id}/summary").json()
    assert summary["ga4_connected"] is False
    assert "No GA4 data yet" in summary["message"]
    assert summary["steps"] == []

    exits = client.get(f"/api/v1/projects/{project_id}/funnel/exits").json()
    assert exits["ga4_connected"] is False
    assert exits["pages"] == []

    sync = client.post(
        f"/api/v1/projects/{project_id}/funnels/{funnel_id}/sync")
    assert sync.status_code == 422  # GA4 not connected: refused, not faked

    deleted = client.delete(f"/api/v1/funnels/{funnel_id}",
                            params={"project_id": project_id})
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/projects/{project_id}/funnels").json() == []


def test_funnel_requires_at_least_one_step(client):
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/funnels",
                    json={"name": "Empty", "steps": []})
    assert r.status_code == 422


# --- regression: SEO sync must not 500 on a bad PSI payload -------------

NULL_PSI_PAYLOADS = [
    ({"lighthouseResult": None}, None),
    ({"lighthouseResult": {"categories": None, "audits": {}}}, None),
    ({"lighthouseResult": {"categories": {"performance": None}, "audits": {}}}, None),
    ({"lighthouseResult": {"categories": {"performance": {"score": 0.77}},
                           "audits": {"largest-contentful-paint": None}}}, 77.0),
    ({"lighthouseResult": {"categories": {"performance": {"score": 0.5}},
                           "audits": None}}, 50.0),
    (["not", "a", "dict"], None),
]


async def test_fetch_pagespeed_degrades_on_null_psi_payloads():
    """Regression: PSI sometimes returns null where a dict is expected.
    That used to raise AttributeError out of fetch_pagespeed, abort the
    sync, and roll back every page already checked (live: 500 after ~30s,
    the time Google takes to run Lighthouse, with nothing saved)."""
    from app.services.seo import fetch_pagespeed

    for payload, expected_score in NULL_PSI_PAYLOADS:
        def handler(request, payload=payload):
            return httpx.Response(200, json=payload)

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await fetch_pagespeed(
                "https://www.littlelove.site/", "dummy-key", "mobile", client)
        # The null parts degrade; any score that is actually present survives.
        assert result["score"] == expected_score
        assert result["error"] == ""  # degraded, no invented score, no raise


class _FakeSeoResponse:
    def __init__(self, status_code=200, text="", json_data=None):
        self.status_code = status_code
        self.text = text
        self._json = json_data

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("error", request=httpx.Request("GET", "https://x/"),
                                        response=self)


def _fake_seo_client(psi_payload=None, fail_url=None, psi_delay=0.0, page_delay=0.0):
    """Fake httpx.AsyncClient for run_seo_sync: HTML for pages, a canned
    payload for PageSpeed, optionally a hard failure on one page URL.
    page_delay sleeps before each page fetch, so a background sync is still
    running when the test first polls it."""
    import asyncio

    calls: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            url = str(url)
            if "pagespeedonline" in url:
                calls.append(url)
                if psi_delay:
                    await asyncio.sleep(psi_delay)
                params = kwargs.get("params", {})
                calls.append(f"psi:{params.get('strategy')}")
                return _FakeSeoResponse(200, json_data=psi_payload)
            if fail_url is not None and url == fail_url:
                raise RuntimeError("boom")
            if page_delay:
                await asyncio.sleep(page_delay)
            return _FakeSeoResponse(200, text=(
                "<html><head><title>A fine page title here</title>"
                "<meta name=\"description\" content=\"A fine description here.\">"
                "<link rel=\"canonical\" href=\"https://example.test/\">"
                "</head><body><h1>Hi</h1></body></html>"))

    FakeClient.calls = calls  # type: ignore[attr-defined]
    return FakeClient


def test_seo_sync_with_null_psi_payload_saves_page_and_returns_201(client, monkeypatch):
    import app.services.seo as seo_service

    monkeypatch.setenv("PSI_API_KEY", "dummy-test-key")
    monkeypatch.setattr(seo_service.httpx, "AsyncClient",
                        _fake_seo_client(psi_payload={"lighthouseResult": None}))
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync", json={
        "urls": ["https://example.test/"]})
    assert r.status_code == 201, r.text
    snap = r.json()
    assert snap["pages_checked"] == 1
    assert snap["avg_mobile_score"] is None
    pages = client.get(f"/api/v1/projects/{project_id}/seo/pages",
                       params={"snapshot_id": snap["id"]}).json()
    assert len(pages) == 1
    assert pages[0]["mobile_score"] is None


def test_seo_sync_saves_finished_pages_when_a_later_page_fails(client, monkeypatch):
    import app.services.seo as seo_service

    monkeypatch.setattr(seo_service.httpx, "AsyncClient",
                        _fake_seo_client(fail_url="https://example.test/bad"))
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync", json={
        "urls": ["https://example.test/ok", "https://example.test/bad",
                 "https://example.test/also-ok"]})
    assert r.status_code == 201, r.text
    snap = r.json()
    assert snap["pages_checked"] == 3
    pages = client.get(f"/api/v1/projects/{project_id}/seo/pages",
                       params={"snapshot_id": snap["id"]}).json()
    assert len(pages) == 3
    by_url = {p["url"]: p for p in pages}
    assert by_url["https://example.test/ok"]["status_code"] == 200
    assert any(i["code"] == "page_check_failed"
               for i in by_url["https://example.test/bad"]["issues"])
    assert by_url["https://example.test/also-ok"]["status_code"] == 200


def test_seo_sync_runs_mobile_and_desktop_pagespeed_concurrently(client, monkeypatch):
    import time

    import app.services.seo as seo_service

    full = {"lighthouseResult": {"categories": {"performance": {"score": 0.8}},
                                 "audits": {"largest-contentful-paint": {"numericValue": 1000}}}}
    monkeypatch.setenv("PSI_API_KEY", "dummy-test-key")
    fake = _fake_seo_client(psi_payload=full, psi_delay=0.5)
    monkeypatch.setattr(seo_service.httpx, "AsyncClient", fake)
    project_id = _project(client)
    started = time.monotonic()
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync", json={
        "urls": ["https://example.test/"]})
    elapsed = time.monotonic() - started
    assert r.status_code == 201, r.text
    assert r.json()["avg_mobile_score"] == 80.0
    assert r.json()["avg_desktop_score"] == 80.0
    assert "psi:mobile" in fake.calls and "psi:desktop" in fake.calls
    # Sequential would take ~1.0s (two 0.5s calls); concurrent takes ~0.5s.
    assert elapsed < 0.9, elapsed


# --- background sync jobs -------------------------------------------------

def _poll_job(client, project_id, job_id, timeout=15.0):
    """Poll a sync job until it leaves 'running'. Returns (final job, states
    seen along the way) so tests can prove progress was visible, not just
    the final state."""
    import time

    seen: list[str] = []
    deadline = time.monotonic() + timeout
    while True:
        r = client.get(f"/api/v1/projects/{project_id}/seo/sync-jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()
        if job["state"] not in seen:
            seen.append(job["state"])
        if job["state"] in ("done", "failed"):
            return job, seen
        assert time.monotonic() < deadline, f"job stuck running: {job}"
        time.sleep(0.1)


def test_background_sync_returns_202_and_completes(client, monkeypatch):
    """Starting a background sync returns immediately (202) with a job id
    and the snapshot id; the sync then finishes on the server loop and
    polling reports done with the real snapshot."""
    import app.services.seo as seo_service

    monkeypatch.setattr(seo_service.httpx, "AsyncClient", _fake_seo_client())
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync?background=true",
                    json={"urls": ["https://example.test/"]})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] == "running"
    assert job["snapshot_id"]
    assert job["pages_total"] == 1
    assert job["pages_checked"] == 0
    done, _seen = _poll_job(client, project_id, job["id"])
    assert done["state"] == "done"
    assert done["pages_checked"] == 1
    assert done["snapshot_id"] == job["snapshot_id"]
    assert done["error"] == ""
    summary = client.get(f"/api/v1/projects/{project_id}/seo/summary").json()
    assert summary["pages_checked"] == 1
    assert summary["latest_snapshot"]["id"] == job["snapshot_id"]


def test_background_sync_poll_shows_progress_then_done(client, monkeypatch):
    """While a 3-page sync runs, polling shows 'running' with pages_checked
    climbing; at the end it is 'done' with all 3 pages saved."""
    import app.services.seo as seo_service

    monkeypatch.setattr(seo_service.httpx, "AsyncClient",
                        _fake_seo_client(page_delay=0.4))
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync?background=true",
                    json={"urls": ["https://example.test/1", "https://example.test/2",
                                   "https://example.test/3"]})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    done, seen = _poll_job(client, project_id, job_id)
    assert "running" in seen  # progress was visible mid-run, not just at the end
    assert done["state"] == "done"
    assert done["pages_checked"] == 3
    pages = client.get(f"/api/v1/projects/{project_id}/seo/pages",
                       params={"snapshot_id": done["snapshot_id"]}).json()
    assert len(pages) == 3


def test_background_sync_reports_failure_not_success(client, monkeypatch):
    """If the sync itself blows up, the job reports 'failed' with the
    error, the snapshot notes say the sync failed, and nothing pretends
    the check succeeded."""
    import app.services.seo as seo_service

    async def boom(*args, **kwargs):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(seo_service, "run_seo_sync", boom)
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync?background=true",
                    json={"urls": ["https://example.test/"]})
    assert r.status_code == 202, r.text
    failed, _seen = _poll_job(client, project_id, r.json()["id"])
    assert failed["state"] == "failed"
    assert "kaboom" in failed["error"]
    assert failed["pages_checked"] == 0
    summary = client.get(f"/api/v1/projects/{project_id}/seo/summary").json()
    assert summary["latest_snapshot"]["id"] == failed["snapshot_id"]
    assert "kaboom" in summary["latest_snapshot"]["notes"]
    assert summary["pages_checked"] == 0


def test_sync_job_poll_unknown_or_other_project_is_404(client):
    project_id = _project(client)
    assert client.get(
        f"/api/v1/projects/{project_id}/seo/sync-jobs/does-not-exist").status_code == 404
    other_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync?background=true",
                    json={"urls": ["https://seo-test.invalid/unreachable"]})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    # Same job id under a different project must not leak.
    assert client.get(
        f"/api/v1/projects/{other_id}/seo/sync-jobs/{job_id}").status_code == 404
    done, _seen = _poll_job(client, project_id, job_id)
    assert done["state"] == "done"


def test_sync_without_background_flag_stays_synchronous(client, monkeypatch):
    """The default (no ?background) still awaits the sync and returns 201
    with the finished snapshot, exactly as before."""
    import app.services.seo as seo_service

    monkeypatch.setattr(seo_service.httpx, "AsyncClient", _fake_seo_client())
    project_id = _project(client)
    r = client.post(f"/api/v1/projects/{project_id}/seo/sync",
                    json={"urls": ["https://example.test/"]})
    assert r.status_code == 201, r.text
    assert r.json()["pages_checked"] == 1
