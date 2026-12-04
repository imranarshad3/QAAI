"""SEO and funnel (Step 0 + Step 1) API checks.

Covers: pure SEO rules, the inspector's new fields, SEO status/connect/sync
without a PageSpeed key, funnel CRUD, and the honest 'No GA4 data yet'
responses. No external HTTP is made: the sync test uses a local URL the
test server itself cannot reach, so it exercises the unreachable-page path.
"""

from __future__ import annotations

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
