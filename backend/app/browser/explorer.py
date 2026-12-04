"""Bounded website exploration.

A breadth-first walk that never leaves the approved scope, never exceeds the
approved page/depth/time budget, and never performs a state-changing action.
It only looks: navigate, inspect, screenshot. Anything that would submit,
upload, delete or pay is recorded as an observation for a human to decide on.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.browser.executor import BrowserSession, RunCancelled
from app.browser.scope import (
    APPROVAL_REQUIRED_ACTIONS,
    BrowserScope,
    check_navigation,
    host_of,
    normalize_url,
)
from app.redaction import redact_url

log = logging.getLogger("verity.explorer")

# Extensions worth no page visit: a crawl of binaries wastes the page budget.
SKIP_SUFFIXES = (
    ".pdf", ".zip", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".webp", ".ico", ".mp4", ".mp3", ".woff", ".woff2", ".ttf", ".css", ".js",
    ".csv", ".xlsx", ".docx", ".exe", ".dmg",
)

# Link text that usually ends a session or destroys data: enumerate, never click.
DESTRUCTIVE_HINTS = (
    "logout", "log out", "sign out", "delete", "remove", "deactivate",
    "cancel subscription", "close account", "reset", "wipe",
)


@dataclass(slots=True)
class PageRecord:
    url: str
    depth: int
    title: str = ""
    status: str = "visited"
    reason: str = ""
    screenshot: Path | None = None
    inventory: dict[str, Any] = field(default_factory=dict)
    risky_controls: list[dict[str, str]] = field(default_factory=list)
    load_ms: int = 0
    # SEO facts from _INSPECT_JS (meta_description, canonical, og_title,
    # h1_texts, images_missing_alt_count). Empty until the page is visited.
    seo: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExplorationOutput:
    pages: list[PageRecord] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    stop_reason: str = "completed"
    evidence: dict[str, Any] = field(default_factory=dict)
    browser_version: str = ""

    def summary(self) -> dict[str, Any]:
        visited = [p for p in self.pages if p.status == "visited"]
        return {
            "pages_visited": len(visited),
            "pages_failed": len(self.pages) - len(visited),
            "links_skipped": len(self.skipped),
            "max_depth_reached": max((p.depth for p in self.pages), default=0),
            "forms_found": sum(p.inventory.get("counts", {}).get("forms", 0) for p in visited),
            "inputs_found": sum(p.inventory.get("counts", {}).get("inputs", 0) for p in visited),
            "risky_controls": sum(len(p.risky_controls) for p in visited),
            "pages_with_seo_issues": sum(
                1 for p in visited
                if not p.seo.get("meta_description") or not p.title
                or not p.seo.get("h1_texts")
                or p.seo.get("images_missing_alt_count", 0) > 0),
            "stop_reason": self.stop_reason,
        }


def _should_skip(url: str) -> str:
    low = url.lower().split("?")[0]
    if low.endswith(SKIP_SUFFIXES):
        return "Not an HTML page."
    if low.startswith(("mailto:", "tel:", "javascript:", "data:", "blob:")):
        return "Not a navigable web page."
    return ""


def _risky_controls(inventory: dict[str, Any]) -> list[dict[str, str]]:
    """Name the controls a human must approve before anything touches them."""
    out: list[dict[str, str]] = []
    for btn in inventory.get("buttons", []):
        label = (btn.get("text") or "").strip()
        low = label.lower()
        if not label:
            continue
        if any(h in low for h in DESTRUCTIVE_HINTS):
            out.append({"label": label[:120], "kind": "button", "why": "destructive wording"})
        elif any(a in low for a in APPROVAL_REQUIRED_ACTIONS):
            out.append({"label": label[:120], "kind": "button", "why": "state-changing wording"})
    for link in inventory.get("links", []):
        low = (link.get("text") or "").lower()
        if any(h in low for h in DESTRUCTIVE_HINTS):
            out.append({"label": (link.get("text") or "")[:120], "kind": "link",
                        "why": "destructive wording"})
    for form in inventory.get("forms", []):
        if form.get("hasPassword"):
            out.append({"label": form.get("action", "")[:120] or "(form)", "kind": "form",
                        "why": "credential field present"})
    # Deduplicate on label+kind; a nav link repeats on every page.
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for item in out:
        key = (item["label"], item["kind"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[:40]


async def explore(
    scope: BrowserScope,
    *,
    artifacts_dir: Path,
    start_urls: list[str] | None = None,
    capture_screenshots: bool = True,
    engine: str = "chromium",
    headless: bool = True,
    viewport: str = "1440x900",
    nav_timeout_ms: int = 30_000,
    action_timeout_ms: int = 10_000,
    cancel_check: Any = None,
    on_page: Any = None,
) -> ExplorationOutput:
    """Walk the site breadth-first inside `scope` and report what is there."""
    out = ExplorationOutput()
    deadline = time.monotonic() + max(30, scope.timeout_s)
    seeds = [u for u in (start_urls or [scope.base_url]) if u]

    queue: deque[tuple[str, int]] = deque()
    seen: set[str] = set()
    for seed in seeds:
        key = normalize_url(seed)
        if key not in seen:
            seen.add(key)
            queue.append((seed, 0))

    async with BrowserSession(
        scope, artifacts_dir=artifacts_dir, engine=engine, headless=headless,
        viewport=viewport, nav_timeout_ms=nav_timeout_ms,
        action_timeout_ms=action_timeout_ms, cancel_check=cancel_check,
    ) as session:
        out.browser_version = session.browser_version
        while queue:
            if len(out.pages) >= scope.max_pages:
                out.stop_reason = f"Page budget reached ({scope.max_pages})."
                break
            if time.monotonic() > deadline:
                out.stop_reason = f"Time budget reached ({scope.timeout_s}s)."
                break

            url, depth = queue.popleft()
            try:
                record = await _visit(session, url, depth,
                                      capture_screenshots=capture_screenshots)
            except RunCancelled:
                out.stop_reason = "Cancelled by user."
                break
            out.pages.append(record)
            if on_page is not None:
                await _notify(on_page, record, len(out.pages))

            if record.status != "visited" or depth >= scope.max_depth:
                continue

            for link in record.inventory.get("links", []):
                href = str(link.get("href") or "")
                if not href:
                    continue
                key = normalize_url(href)
                if key in seen:
                    continue
                reason = _should_skip(href)
                if not reason:
                    verdict = check_navigation(href, scope)
                    if not verdict.allowed:
                        reason = verdict.reason
                if reason:
                    seen.add(key)
                    if len(out.skipped) < 300:
                        out.skipped.append({"url": redact_url(href), "reason": reason,
                                            "host": host_of(href)})
                    continue
                seen.add(key)
                queue.append((href, depth + 1))

        out.evidence = session.evidence.as_dict()

    return out


async def _visit(session: BrowserSession, url: str, depth: int, *,
                 capture_screenshots: bool) -> PageRecord:
    started = time.monotonic()
    record = PageRecord(url=redact_url(url), depth=depth)
    try:
        await session.navigate(url)
    except RunCancelled:
        raise
    except Exception as exc:  # noqa: BLE001 - one bad page must not end the crawl
        record.status = "failed"
        record.reason = f"{type(exc).__name__}: {str(exc).splitlines()[0][:300]}"
        record.load_ms = int((time.monotonic() - started) * 1000)
        log.info("exploration could not load a page: %s", record.reason)
        return record

    await session.stabilize(freeze_animations=capture_screenshots)
    record.inventory = await session.inspect_page()
    record.title = str(record.inventory.get("title") or "")
    record.seo = {
        "meta_description": record.inventory.get("meta_description", ""),
        "canonical": record.inventory.get("canonical", ""),
        "og_title": record.inventory.get("og_title", ""),
        "h1_texts": record.inventory.get("h1_texts", []),
        "images_missing_alt_count": record.inventory.get("images_missing_alt_count", 0),
    }
    record.risky_controls = _risky_controls(record.inventory)
    record.load_ms = int((time.monotonic() - started) * 1000)
    if capture_screenshots:
        record.screenshot = await session.screenshot(f"page-{depth}-{record.title or 'untitled'}")
    return record


async def _notify(callback: Any, record: PageRecord, index: int) -> None:
    try:
        result = callback(record, index)
        if hasattr(result, "__await__"):
            await result
    except Exception as exc:  # noqa: BLE001 - progress reporting is not the crawl's job
        log.warning("exploration progress callback failed: %s", type(exc).__name__)
