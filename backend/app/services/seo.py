"""SEO checks: self-crawl of a page's HTML plus PageSpeed Insights.

No secret is stored here or in the database. The PageSpeed key comes from
the PSI_API_KEY environment variable (config.psi_api_key) and is only ever
sent to Google's PageSpeed API. Without it, sync still runs the self-crawl
checks and reports that PageSpeed was skipped.
"""

from __future__ import annotations

import asyncio
import os
import ssl
import time
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

import httpx
from sqlmodel import Session, select

from app.models import SeoConnection, SeoPageCheck, SeoSnapshot, utcnow

PSI_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

# Pages checked when a sync runs against an environment and no explicit URLs
# are given. Generic shop paths, capped by MAX_PAGES_PER_SYNC.
DEFAULT_PATHS = [
    "/", "/collections", "/about", "/gifting", "/journal",
    "/shipping", "/returns", "/payments", "/privacy", "/contact",
]
MAX_PAGES_PER_SYNC = 10

TITLE_MAX = 60
TITLE_MIN = 10
META_MAX = 160
META_MIN = 50


def seo_checks(*, title: str = "", meta_description: str = "", canonical: str = "",
               h1_count: int = 0, images_total: int = 0, images_missing_alt: int = 0,
               status_code: int | None = None) -> list[dict[str, str]]:
    """Pure rules over one page's SEO facts. No I/O, so tests can call it."""
    issues: list[dict[str, str]] = []
    if status_code is not None and status_code != 200:
        issues.append({"code": "page_error", "severity": "critical",
                       "message": f"Page returned HTTP {status_code}."})
    if not title:
        issues.append({"code": "title_missing", "severity": "critical",
                       "message": "Page has no <title>."})
    elif len(title) > TITLE_MAX:
        issues.append({"code": "title_too_long", "severity": "major",
                       "message": f"Title is {len(title)} characters (over {TITLE_MAX})."})
    elif len(title) < TITLE_MIN:
        issues.append({"code": "title_too_short", "severity": "minor",
                       "message": f"Title is only {len(title)} characters."})
    if not meta_description:
        issues.append({"code": "meta_missing", "severity": "major",
                       "message": "Page has no meta description."})
    elif len(meta_description) > META_MAX:
        issues.append({"code": "meta_too_long", "severity": "major",
                       "message": f"Meta description is {len(meta_description)} characters "
                                  f"(over {META_MAX})."})
    elif len(meta_description) < META_MIN:
        issues.append({"code": "meta_too_short", "severity": "minor",
                       "message": f"Meta description is only {len(meta_description)} characters."})
    if not canonical:
        issues.append({"code": "canonical_missing", "severity": "minor",
                       "message": "Page has no canonical link."})
    if h1_count == 0:
        issues.append({"code": "no_h1", "severity": "major",
                       "message": "Page has no <h1>."})
    elif h1_count > 1:
        issues.append({"code": "multiple_h1", "severity": "minor",
                       "message": f"Page has {h1_count} <h1> elements."})
    if images_missing_alt:
        issues.append({"code": "image_alt_missing", "severity": "major",
                       "message": f"{images_missing_alt} of {images_total} images "
                                  "are missing alt text."})
    return issues


class _SeoHtmlParser(HTMLParser):
    """Stdlib-only parser: title, meta description, canonical, OG, H1s, imgs."""

    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self.meta_description = ""
        self.canonical = ""
        self.og_title = ""
        self.h1_texts: list[str] = []
        self.images_total = 0
        self.images_missing_alt = 0
        self._in_title = False
        self._in_h1 = False
        self._h1_buf = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            name = (a.get("name") or "").lower()
            prop = (a.get("property") or "").lower()
            if name == "description" and a.get("content"):
                self.meta_description = str(a["content"])
            elif prop == "og:title" and a.get("content"):
                self.og_title = str(a["content"])
        elif tag == "link" and (a.get("rel") or "").lower() == "canonical":
            self.canonical = str(a.get("href") or "")
        elif tag == "h1":
            self._in_h1 = True
            self._h1_buf = ""
        elif tag == "img":
            self.images_total += 1
            if a.get("alt") is None:
                self.images_missing_alt += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag == "h1":
            self._in_h1 = False
            self.h1_texts.append(self._h1_buf.strip())

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if self._in_h1:
            self._h1_buf += data


def parse_seo_html(html: str, base_url: str = "") -> dict[str, Any]:
    parser = _SeoHtmlParser()
    parser.feed(html)
    canonical = parser.canonical
    if canonical and base_url and not canonical.startswith(("http://", "https://")):
        canonical = urljoin(base_url, canonical)
    return {
        "title": parser.title.strip()[:300],
        "meta_description": parser.meta_description.strip(),
        "canonical": canonical,
        "og_title": parser.og_title.strip(),
        "h1_texts": parser.h1_texts,
        "h1_count": len(parser.h1_texts),
        "images_total": parser.images_total,
        "images_missing_alt": parser.images_missing_alt,
    }


async def fetch_page_seo(url: str, client: httpx.AsyncClient) -> dict[str, Any]:
    """GET one page and run the self-crawl checks on its HTML."""
    started = time.monotonic()
    try:
        resp = await client.get(url, follow_redirects=True)
        load_ms = int((time.monotonic() - started) * 1000)
        parsed = parse_seo_html(resp.text, base_url=url)
        parsed.update({
            "url": url, "status_code": resp.status_code, "load_ms": load_ms,
            "has_og": bool(parsed["og_title"]),
            "h1_text": parsed["h1_texts"][0] if parsed["h1_texts"] else "",
        })
        parsed["issues"] = seo_checks(
            title=parsed["title"], meta_description=parsed["meta_description"],
            canonical=parsed["canonical"], h1_count=parsed["h1_count"],
            images_total=parsed["images_total"],
            images_missing_alt=parsed["images_missing_alt"],
            status_code=resp.status_code,
        )
        return parsed
    except httpx.HTTPError as exc:
        load_ms = int((time.monotonic() - started) * 1000)
        return {
            "url": url, "status_code": None, "load_ms": load_ms,
            "title": "", "meta_description": "", "canonical": "", "og_title": "",
            "h1_texts": [], "h1_count": 0, "h1_text": "", "has_og": False,
            "images_total": 0, "images_missing_alt": 0,
            "issues": [{"code": "page_unreachable", "severity": "critical",
                        "message": f"Page could not be fetched ({type(exc).__name__})."}],
        }


async def fetch_pagespeed(url: str, api_key: str, strategy: str,
                          client: httpx.AsyncClient) -> dict[str, Any]:
    """One PageSpeed Insights call. Returns scores/vitals, or an error string.

    Never raises for a bad PSI payload: the API sometimes returns null where
    a dict is expected (lighthouseResult / categories / an audit entry), and
    a null there used to raise AttributeError out of this function, abort the
    whole sync, and roll back every page already checked (the request session
    rolls back on any error). Any such shape now degrades to an error string.

    PSI calls routinely take 30-60s (Google runs Lighthouse), so they get a
    longer per-request timeout than the shared client's 30s default, plus one
    retry on timeout. A timeout still degrades to an error string, never a 500.
    """
    last_exc: Exception | None = None
    for _attempt in range(2):
        try:
            resp = await client.get(PSI_URL, params={
                "url": url, "strategy": strategy, "key": api_key,
                "category": "performance",
            }, timeout=120.0)
            resp.raise_for_status()
            result = _as_dict(resp.json())
            lighthouse = _as_dict(result.get("lighthouseResult"))
            categories = _as_dict(lighthouse.get("categories"))
            audits = _as_dict(lighthouse.get("audits"))
            perf = _as_dict(categories.get("performance")).get("score")
            return {
                "score": round(perf * 100, 1) if isinstance(perf, (int, float)) else None,
                "lcp_ms": _audit_value(audits, "largest-contentful-paint"),
                "cls": _audit_value(audits, "cumulative-layout-shift"),
                "inp_ms": _audit_value(audits, "interaction-to-next-paint"),
                "error": "",
            }
        except httpx.TimeoutException as exc:
            last_exc = exc
            continue
        except (httpx.HTTPError, ValueError, AttributeError, TypeError) as exc:
            return {"score": None, "lcp_ms": None, "cls": None, "inp_ms": None,
                    "error": f"PageSpeed {strategy} failed: {type(exc).__name__}"}
    err_name = type(last_exc).__name__ if last_exc else "Timeout"
    return {"score": None, "lcp_ms": None, "cls": None, "inp_ms": None,
            "error": f"PageSpeed {strategy} failed: {err_name}"}


def _as_dict(value: Any) -> dict[str, Any]:
    """PSI payloads sometimes carry null where a dict is expected."""
    return value if isinstance(value, dict) else {}


def _audit_value(audits: dict[str, Any], key: str) -> float | None:
    entry = audits.get(key)
    value = entry.get("numericValue") if isinstance(entry, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def default_sync_urls(base_url: str) -> list[str]:
    base = base_url.rstrip("/")
    return [base + path for path in DEFAULT_PATHS[:MAX_PAGES_PER_SYNC]]


def _touch_connection(session: Session, project_id: str, source: str,
                      status: str, error: str = "") -> None:
    conn = session.exec(
        select(SeoConnection).where(
            SeoConnection.project_id == project_id, SeoConnection.source == source)
    ).first()
    if conn is None:
        conn = SeoConnection(project_id=project_id, source=source)
        session.add(conn)
    conn.status = status
    conn.last_sync_at = utcnow()
    conn.last_error = error[:500]
    conn.updated_at = utcnow()


async def _check_page(url: str, client: httpx.AsyncClient,
                      psi_api_key: str | None) -> tuple[dict[str, Any], float | None,
                                                       float | None, list[dict[str, str]],
                                                       list[str]]:
    """Self-crawl one page plus PageSpeed (mobile + desktop concurrently).

    Never raises for a bad page or a bad PSI payload: failures come back as
    issues / error strings (see fetch_page_seo and fetch_pagespeed).
    Returns (page, mobile_score, desktop_score, issues, psi_errors).
    """
    page = await fetch_page_seo(url, client)
    mobile_score = desktop_score = None
    psi_errors: list[str] = []
    if psi_api_key:
        # Concurrent, not sequential: a PSI call can take ~30s (Google runs
        # Lighthouse), so sequential mobile+desktop was up to 60s per page.
        mobile, desktop = await asyncio.gather(
            fetch_pagespeed(url, psi_api_key, "mobile", client),
            fetch_pagespeed(url, psi_api_key, "desktop", client),
        )
        mobile_score, desktop_score = mobile["score"], desktop["score"]
        for result in (mobile, desktop):
            if result["error"]:
                psi_errors.append(result["error"])
        page["lcp_ms"] = mobile.get("lcp_ms")
        page["cls"] = mobile.get("cls")
        page["inp_ms"] = mobile.get("inp_ms")
    issues = list(page["issues"])
    if psi_api_key and mobile_score is not None and mobile_score < 50:
        issues.append({"code": "pagespeed_mobile_low", "severity": "major",
                       "message": f"Mobile PageSpeed is {mobile_score} (under 50)."})
    return page, mobile_score, desktop_score, issues, psi_errors


def create_seo_snapshot(session: Session, project_id: str,
                        environment_id: str | None,
                        psi_api_key: str | None) -> SeoSnapshot:
    """Create and commit one snapshot row.

    The snapshot is committed immediately, before any slow call: a background
    sync creates it up front so the caller can poll progress against it, and
    a sync that dies mid-way still leaves its finished pages visible.
    """
    snapshot = SeoSnapshot(
        project_id=project_id, environment_id=environment_id,
        source="pagespeed" if psi_api_key else "self_crawl",
    )
    session.add(snapshot)
    session.flush()
    session.commit()  # snapshot exists even if the sync dies below
    return snapshot


async def run_seo_sync(session: Session, project_id: str, urls: list[str],
                       psi_api_key: str | None = None,
                       environment_id: str | None = None,
                       snapshot_id: str | None = None) -> SeoSnapshot:
    """Run one SEO sync: self-crawl every URL, PageSpeed when a key exists.

    Durability: the snapshot is committed before any slow call, and each
    finished page is committed as it completes. The request session rolls
    back on any error, so without this a single bad page (or a slow PSI
    call that fails) used to discard the whole sync — snapshot included —
    and the caller got a 500 with nothing saved.

    A background sync passes snapshot_id for a snapshot created (and
    committed) up front; a synchronous sync passes none and one is created
    here. The snapshot must belong to this project.
    """
    if snapshot_id is not None:
        snapshot = session.get(SeoSnapshot, snapshot_id)
        if snapshot is None or snapshot.project_id != project_id:
            raise ValueError(f"Unknown SEO snapshot {snapshot_id}")
    else:
        snapshot = create_seo_snapshot(session, project_id, environment_id,
                                       psi_api_key)
    mobile_scores: list[float] = []
    desktop_scores: list[float] = []
    psi_errors: list[str] = []
    # trust_env=False: the host's proxy variables (e.g. a dev machine's
    # NO_PROXY list) must never decide how the target site is reached, and
    # a malformed entry there must not break the client entirely. The proxy
    # itself is still honoured when one is configured (some sandboxes and
    # corporate networks have no direct internet), passed explicitly here.
    proxy = (
        os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
        or os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY")
    )
    # Verify against the OS trust store (ssl.create_default_context), not
    # httpx's bundled bundle: intercepting proxies (corporate / sandbox
    # egress) install their CA in the OS store, and the bundled one would
    # reject the site as self-signed. Never verify=False.
    async with httpx.AsyncClient(timeout=30.0, trust_env=False, proxy=proxy or None,
                                 verify=ssl.create_default_context(),
                                 headers={"User-Agent": "VerityQA/0.1"}) as client:
        for url in urls[:MAX_PAGES_PER_SYNC]:
            try:
                page, mobile_score, desktop_score, issues, page_psi_errors = (
                    await _check_page(url, client, psi_api_key))
                psi_errors.extend(page_psi_errors)
                if mobile_score is not None:
                    mobile_scores.append(mobile_score)
                if desktop_score is not None:
                    desktop_scores.append(desktop_score)
                session.add(SeoPageCheck(
                    snapshot_id=snapshot.id, project_id=project_id, url=url,
                    status_code=page["status_code"], title=page["title"],
                    title_length=len(page["title"]),
                    meta_description=page["meta_description"],
                    meta_length=len(page["meta_description"]),
                    canonical=page["canonical"], has_og=page["has_og"],
                    h1_count=page["h1_count"], h1_text=page["h1_text"],
                    images_total=page["images_total"],
                    images_missing_alt=page["images_missing_alt"],
                    load_ms=page["load_ms"], mobile_score=mobile_score,
                    desktop_score=desktop_score, lcp_ms=page.get("lcp_ms"),
                    cls_score=page.get("cls"), inp_ms=page.get("inp_ms"), issues=issues,
                ))
                snapshot.pages_checked += 1
                if issues:
                    snapshot.pages_with_issues += 1
            except Exception as exc:
                # One page failing in a way the checks above did not expect
                # must not lose the pages already saved, nor abort the rest.
                session.rollback()
                session.add(SeoPageCheck(
                    snapshot_id=snapshot.id, project_id=project_id, url=url,
                    issues=[{"code": "page_check_failed", "severity": "major",
                             "message": f"Page check failed ({type(exc).__name__})."}]))
                snapshot.pages_checked += 1
                snapshot.pages_with_issues += 1
            session.commit()
    snapshot.avg_mobile_score = (
        round(sum(mobile_scores) / len(mobile_scores), 1) if mobile_scores else None)
    snapshot.avg_desktop_score = (
        round(sum(desktop_scores) / len(desktop_scores), 1) if desktop_scores else None)
    snapshot.captured_at = datetime.now(UTC)
    if not psi_api_key:
        snapshot.notes = "PageSpeed skipped: no PSI_API_KEY in the server environment."
    elif psi_errors:
        snapshot.notes = "; ".join(sorted(set(psi_errors)))[:500]
    _touch_connection(session, project_id, "self_crawl", "connected")
    if psi_api_key:
        _touch_connection(session, project_id, "pagespeed",
                          "error" if psi_errors else "connected",
                          snapshot.notes if psi_errors else "")
    session.commit()
    return snapshot
