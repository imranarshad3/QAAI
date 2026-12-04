"""Playwright step interpreter: the single execution engine.

Test runs, website exploration, visual capture and fix verification all drive
this class, so scope enforcement, evidence capture and cancellation exist once.

Every navigation, redirect and request passes through app.browser.scope. Steps
come from an approved, snapshotted test case; this module never takes an action
that was not in that snapshot.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.browser.scope import (
    BrowserScope,
    ScopeDecision,
    check_action,
    check_navigation,
    normalize_url,
)
from app.enums import StepStatus
from app.redaction import redact_text, redact_url

log = logging.getLogger("verity.browser")

# Console levels worth keeping as evidence.
CAPTURED_CONSOLE_LEVELS = {"error", "warning"}


@dataclass(slots=True)
class StepOutcome:
    index: int
    action: str
    target: str
    expected: str
    actual: str
    status: StepStatus
    duration_ms: int
    url_at_step: str = ""
    screenshot: Path | None = None


@dataclass(slots=True)
class Evidence:
    console_errors: list[dict[str, Any]] = field(default_factory=list)
    failed_requests: list[dict[str, Any]] = field(default_factory=list)
    blocked_navigations: list[dict[str, Any]] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "console_errors": self.console_errors,
            "failed_requests": self.failed_requests,
            "blocked_navigations": self.blocked_navigations,
            "page_errors": self.page_errors,
        }


class RunCancelled(Exception):
    """Raised when a cancel flag is observed between steps."""


class BrowserUnavailable(RuntimeError):
    """No browser can be started on this server (e.g. Chromium is not installed).

    The runner records this as the run's error summary, so the message must say
    plainly that the server has no browser instead of leaking a driver error
    such as "Connection closed while reading from the driver".
    """


class BrowserSession:
    """One isolated browser context for one run or exploration."""

    def __init__(
        self,
        scope: BrowserScope,
        *,
        artifacts_dir: Path,
        engine: str = "chromium",
        headless: bool = True,
        viewport: str = "1440x900",
        device_scale_factor: float = 1.0,
        color_scheme: str = "light",
        locale: str = "en-US",
        nav_timeout_ms: int = 30_000,
        action_timeout_ms: int = 10_000,
        cancel_check: Any = None,
    ):
        self.scope = scope
        self.artifacts_dir = artifacts_dir
        self.engine = engine
        self.headless = headless
        self.viewport = _parse_viewport(viewport)
        self.device_scale_factor = device_scale_factor
        self.color_scheme = color_scheme
        self.locale = locale
        self.nav_timeout_ms = nav_timeout_ms
        self.action_timeout_ms = action_timeout_ms
        # Callable returning True when the run should stop.
        self._cancel_check = cancel_check or (lambda: False)

        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self.page: Any = None
        self.evidence = Evidence()
        self.browser_version = ""

    # --- lifecycle ---------------------------------------------------------

    async def __aenter__(self) -> BrowserSession:
        from playwright.async_api import async_playwright

        try:
            self._pw = await async_playwright().start()
            launcher = getattr(self._pw, self.engine, None)
            if launcher is None:
                raise ValueError(f"Unsupported browser engine '{self.engine}'.")

            self._browser = await launcher.launch(headless=self.headless)
        except ValueError:
            # Config error, not a missing browser: keep the original exception.
            await self._stop_driver()
            raise
        except Exception as exc:  # noqa: BLE001 - any launch failure means no browser
            await self._stop_driver()
            detail = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
            raise BrowserUnavailable(
                "Browser is not available on this server: Chromium could not be "
                f"started ({detail}). Browser runs cannot execute here."
            ) from exc
        self.browser_version = f"{self.engine} {self._browser.version}"
        self._context = await self._browser.new_context(
            viewport={"width": self.viewport[0], "height": self.viewport[1]},
            device_scale_factor=self.device_scale_factor,
            color_scheme=self.color_scheme,
            locale=self.locale,
            # Isolated: no stored credentials leak between runs.
            storage_state=None,
            ignore_https_errors=False,
        )
        self._context.set_default_timeout(self.action_timeout_ms)
        self._context.set_default_navigation_timeout(self.nav_timeout_ms)

        await self._context.route("**/*", self._route_guard)
        self.page = await self._context.new_page()
        self._wire_listeners(self.page)
        return self

    async def _stop_driver(self) -> None:
        """Stop the Playwright driver after a failed start; never raise here."""
        stop = getattr(self._pw, "stop", None)
        self._pw = None
        if stop is None:
            return
        try:
            await stop()
        except Exception:  # noqa: BLE001 - teardown must not mask the real error
            pass

    async def __aexit__(self, *_exc: Any) -> None:
        # Close in order; a failure in one must not strand the others.
        for closer in (
            getattr(self._context, "close", None),
            getattr(self._browser, "close", None),
            getattr(self._pw, "stop", None),
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception as exc:  # noqa: BLE001 - teardown must not mask results
                log.warning("browser teardown: %s", type(exc).__name__)

    # --- scope enforcement -------------------------------------------------

    async def _route_guard(self, route: Any, request: Any) -> None:
        """Vet every request, including redirects and subresources."""
        url = request.url
        is_doc = request.resource_type == "document"
        verdict = check_navigation(url, self.scope, is_subresource=not is_doc)
        if verdict.allowed:
            try:
                await route.continue_()
            except Exception:  # noqa: BLE001 - page may have navigated away
                pass
            return

        self.evidence.blocked_navigations.append({
            "url": redact_url(url),
            "resource_type": request.resource_type,
            "reason": verdict.reason,
        })
        log.info("blocked out-of-scope request: %s", verdict.reason)
        try:
            await route.abort("blockedbyclient")
        except Exception:  # noqa: BLE001
            pass

    def _wire_listeners(self, page: Any) -> None:
        def on_console(msg: Any) -> None:
            if msg.type not in CAPTURED_CONSOLE_LEVELS:
                return
            if len(self.evidence.console_errors) >= 200:
                return
            self.evidence.console_errors.append({
                "level": msg.type,
                "text": redact_text(msg.text)[:1000],
                "location": redact_url(str((msg.location or {}).get("url", ""))),
            })

        def on_page_error(exc: Any) -> None:
            if len(self.evidence.page_errors) < 100:
                self.evidence.page_errors.append(redact_text(str(exc))[:1000])

        def on_request_failed(request: Any) -> None:
            if len(self.evidence.failed_requests) >= 200:
                return
            failure = getattr(request, "failure", None) or ""
            # Our own scope blocks are already recorded; don't double-report.
            if "blockedbyclient" in str(failure).lower():
                return
            self.evidence.failed_requests.append({
                "url": redact_url(request.url),
                "method": request.method,
                "resource_type": request.resource_type,
                "failure": redact_text(str(failure))[:300],
            })

        def on_response(response: Any) -> None:
            if response.status < 400 or len(self.evidence.failed_requests) >= 200:
                return
            self.evidence.failed_requests.append({
                "url": redact_url(response.url),
                "status": response.status,
                "method": response.request.method,
                "resource_type": response.request.resource_type,
            })

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("requestfailed", on_request_failed)
        page.on("response", on_response)

    def _check_cancel(self) -> None:
        if self._cancel_check():
            raise RunCancelled("Cancelled by user.")

    # --- target resolution -------------------------------------------------

    def _locator(self, target: str) -> Any:
        """Resolve a human-readable target to a Playwright locator.

        Order follows BROWSER_AUTOMATION.md: accessible role/name, then label,
        placeholder, test id, then CSS. An explicit prefix overrides the guess.
        """
        page = self.page
        t = (target or "").strip()
        if not t:
            raise ValueError("Step has no target.")

        if "=" in t:
            prefix, _, value = t.partition("=")
            prefix = prefix.strip().lower()
            value = value.strip()
            if prefix == "role":
                role, _, name = value.partition(":")
                return page.get_by_role(role.strip(), name=name.strip() or None)
            if prefix in ("label", "aria-label"):
                return page.get_by_label(value)
            if prefix == "placeholder":
                return page.get_by_placeholder(value)
            if prefix in ("testid", "test-id", "data-testid"):
                return page.get_by_test_id(value)
            if prefix == "text":
                return page.get_by_text(value)
            if prefix in ("css", "selector"):
                return page.locator(value)
            if prefix == "xpath":
                return page.locator(f"xpath={value}")

        # Looks like a CSS selector.
        if re.match(r"^[#.\[]|^[a-z]+\[|^[a-z]+\s*>\s*", t):
            return page.locator(t)

        # Otherwise treat it as visible text or an accessible name, which is
        # what a test author most often writes.
        return page.get_by_role(
            "button", name=t
        ).or_(page.get_by_label(t)).or_(page.get_by_placeholder(t)).or_(
            page.get_by_text(t, exact=False)
        ).first

    @staticmethod
    def _resolve_value(step: dict[str, Any], test_data: dict[str, Any]) -> str:
        """Prefer value_ref so credentials live in test data, not in steps."""
        ref = (step.get("value_ref") or "").strip()
        if ref:
            if ref in test_data:
                return str(test_data[ref])
            # Support dotted lookup into nested test data.
            node: Any = test_data
            for part in ref.split("."):
                if isinstance(node, dict) and part in node:
                    node = node[part]
                else:
                    raise ValueError(f"Test data has no value named '{ref}'.")
            return str(node)
        return str(step.get("value") or "")

    # --- step execution ----------------------------------------------------

    async def run_step(
        self,
        index: int,
        step: dict[str, Any],
        *,
        test_data: dict[str, Any] | None = None,
        screenshot_on_pass: bool = False,
        artifact_prefix: str = "step",
    ) -> StepOutcome:
        """Execute one approved step and return its outcome."""
        self._check_cancel()
        started = time.monotonic()
        action = str(step.get("action") or "").strip().lower()
        target = str(step.get("target") or "")
        expected = str(step.get("expected") or "")
        data = test_data or {}

        def done(status: StepStatus, actual: str, shot: Path | None = None) -> StepOutcome:
            return StepOutcome(
                index=index, action=action, target=target, expected=expected,
                actual=actual, status=status,
                duration_ms=int((time.monotonic() - started) * 1000),
                url_at_step=redact_url(self._safe_url()), screenshot=shot,
            )

        verdict = check_action(action, self.scope, target_label=target)
        if verdict.decision is ScopeDecision.needs_approval:
            return done(StepStatus.needs_approval, verdict.reason)
        if verdict.decision is ScopeDecision.block:
            return done(StepStatus.blocked, verdict.reason)

        if action == "manual":
            return done(
                StepStatus.blocked,
                expected or "This step is marked manual and needs a human to perform it.",
            )

        try:
            actual = await self._dispatch(action, step, target, data)
        except RunCancelled:
            raise
        except TimeoutError:
            shot = await self.screenshot(f"{artifact_prefix}-{index}-timeout")
            return done(StepStatus.failed, f"Timed out waiting for '{target}'.", shot)
        except ValueError as exc:
            return done(StepStatus.blocked, str(exc))
        except Exception as exc:  # noqa: BLE001 - map any driver error to a result
            from playwright.async_api import Error as PlaywrightError
            from playwright.async_api import TimeoutError as PWTimeout

            shot = await self.screenshot(f"{artifact_prefix}-{index}-error")
            if isinstance(exc, PWTimeout):
                return done(StepStatus.failed,
                            f"Timed out: {redact_text(str(exc).splitlines()[0])}", shot)
            if isinstance(exc, PlaywrightError):
                first = redact_text(str(exc).splitlines()[0])[:400]
                # An ambiguous locator is an unusable step, not an application defect.
                if "strict mode violation" in first or "resolved to" in first:
                    return done(StepStatus.blocked,
                                f"Target '{target}' is ambiguous: {first}")
                return done(StepStatus.failed, first, shot)
            log.exception("step %d raised %s", index, type(exc).__name__)
            return done(StepStatus.failed,
                        f"{type(exc).__name__}: {redact_text(str(exc))[:300]}", shot)

        if actual.startswith("ASSERTION_FAILED:"):
            shot = await self.screenshot(f"{artifact_prefix}-{index}-failed")
            return done(StepStatus.failed, actual.removeprefix("ASSERTION_FAILED:").strip(), shot)

        shot = await self.screenshot(f"{artifact_prefix}-{index}") if screenshot_on_pass else None
        return done(StepStatus.passed, actual, shot)

    async def _dispatch(self, action: str, step: dict[str, Any], target: str,
                        data: dict[str, Any]) -> str:
        page = self.page

        if action == "navigate":
            return await self.navigate(target or self.scope.base_url)

        if action == "click":
            await self._locator(target).click(timeout=self.action_timeout_ms)
            return f"Clicked '{target}'."

        if action == "fill":
            value = self._resolve_value(step, data)
            await self._locator(target).fill(value, timeout=self.action_timeout_ms)
            # Never echo the value: it may be synthetic-but-sensitive.
            return f"Filled '{target}' with {len(value)} characters."

        if action == "select":
            value = self._resolve_value(step, data)
            await self._locator(target).select_option(value, timeout=self.action_timeout_ms)
            return f"Selected '{value}' in '{target}'."

        if action == "check":
            await self._locator(target).check(timeout=self.action_timeout_ms)
            return f"Checked '{target}'."

        if action == "uncheck":
            await self._locator(target).uncheck(timeout=self.action_timeout_ms)
            return f"Unchecked '{target}'."

        if action == "press":
            key = (step.get("value") or target or "Enter").strip()
            await page.keyboard.press(key)
            return f"Pressed '{key}'."

        if action == "hover":
            await self._locator(target).hover(timeout=self.action_timeout_ms)
            return f"Hovered '{target}'."

        if action == "scroll":
            await page.mouse.wheel(0, int(step.get("value") or 600))
            return "Scrolled the page."

        if action == "wait_for":
            if target:
                await self._locator(target).wait_for(
                    state="visible", timeout=self.action_timeout_ms
                )
                return f"'{target}' became visible."
            await page.wait_for_load_state("networkidle", timeout=self.nav_timeout_ms)
            return "Page reached network idle."

        if action == "assert_visible":
            try:
                await self._locator(target).wait_for(
                    state="visible", timeout=self.action_timeout_ms
                )
            except Exception:  # noqa: BLE001 - absence is the assertion result
                return f"ASSERTION_FAILED: '{target}' was not visible."
            return f"'{target}' is visible."

        if action == "assert_not_visible":
            try:
                await self._locator(target).wait_for(
                    state="hidden", timeout=self.action_timeout_ms
                )
            except Exception:  # noqa: BLE001
                return f"ASSERTION_FAILED: '{target}' was still visible."
            return f"'{target}' is not visible."

        if action == "assert_text":
            wanted = str(step.get("value") or step.get("expected") or "").strip()
            if not wanted:
                raise ValueError("assert_text needs the text to look for.")
            try:
                locator = self._locator(target) if target else page.locator("body")
                await locator.wait_for(state="attached", timeout=self.action_timeout_ms)
                content = (await locator.inner_text()) or ""
            except Exception:  # noqa: BLE001
                content = (await page.content()) or ""
            if wanted.lower() in content.lower():
                return f"Found text '{wanted}'."
            return f"ASSERTION_FAILED: text '{wanted}' was not found."

        if action == "assert_url":
            wanted = str(step.get("value") or step.get("expected") or target or "").strip()
            current = self._safe_url()
            if wanted and wanted.lower() in current.lower():
                return f"URL matches '{wanted}'."
            return (
                f"ASSERTION_FAILED: expected URL to contain '{wanted}' "
                f"but it was '{redact_url(current)}'."
            )

        if action == "screenshot":
            path = await self.screenshot(f"explicit-{int(time.time())}")
            return f"Captured screenshot ({path.name if path else 'failed'})."

        if action == "visual_check":
            # The run layer performs the comparison; this records the capture.
            path = await self.screenshot(f"visual-{_slug(target or self._safe_url())}",
                                         full_page=True)
            return f"Captured visual snapshot ({path.name if path else 'failed'})."

        raise ValueError(f"Action '{action}' is not implemented.")

    # --- navigation and capture -------------------------------------------

    async def navigate(self, url: str) -> str:
        """Navigate, rejecting the target and any redirect that leaves scope."""
        self._check_cancel()
        target = url if re.match(r"^https?://", url) else _join(self.scope.base_url, url)
        verdict = check_navigation(target, self.scope)
        if not verdict.allowed:
            raise ValueError(f"Navigation refused: {verdict.reason}")

        response = await self.page.goto(target, wait_until="domcontentloaded",
                                        timeout=self.nav_timeout_ms)

        # The route guard vets each hop, but confirm where we actually landed.
        final = self._safe_url()
        if final and not check_navigation(final, self.scope).allowed:
            self.evidence.blocked_navigations.append({
                "url": redact_url(final),
                "resource_type": "document",
                "reason": "Redirect left the approved scope.",
            })
            raise ValueError(
                f"Navigation left the approved scope after a redirect to "
                f"'{redact_url(final)}'."
            )
        status = response.status if response else 0
        return f"Navigated to {redact_url(final)} (HTTP {status})."

    def _safe_url(self) -> str:
        try:
            return self.page.url if self.page else ""
        except Exception:  # noqa: BLE001
            return ""

    async def screenshot(self, name: str, *, full_page: bool = False) -> Path | None:
        if self.page is None:
            return None
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        path = self.artifacts_dir / f"{_slug(name)}.png"
        try:
            await self.page.screenshot(path=str(path), full_page=full_page, timeout=15_000)
        except Exception as exc:  # noqa: BLE001 - evidence is best-effort
            log.warning("screenshot '%s' failed: %s", name, type(exc).__name__)
            return None
        return path

    async def stabilize(self, *, wait_selector: str = "", freeze_animations: bool = True) -> None:
        """Quiet the page before a visual capture (VISUAL_REGRESSION.md)."""
        try:
            await self.page.wait_for_load_state("networkidle", timeout=self.nav_timeout_ms)
        except Exception:  # noqa: BLE001 - a busy page still gets captured
            pass
        if freeze_animations:
            try:
                await self.page.add_style_tag(content="""
                    *, *::before, *::after {
                      animation-duration: 0s !important;
                      animation-delay: 0s !important;
                      animation-iteration-count: 1 !important;
                      transition-duration: 0s !important;
                      transition-delay: 0s !important;
                      caret-color: transparent !important;
                      scroll-behavior: auto !important;
                    }
                """)
            except Exception:  # noqa: BLE001
                pass
        if wait_selector:
            try:
                await self.page.locator(wait_selector).first.wait_for(
                    state="visible", timeout=self.action_timeout_ms
                )
            except Exception:  # noqa: BLE001
                pass
        # Let fonts settle; a bare sleep is the reliable cross-engine option.
        await asyncio.sleep(0.4)

    async def inspect_page(self) -> dict[str, Any]:
        """Collect a structured inventory of the current page."""
        page = self.page
        try:
            data = await page.evaluate(_INSPECT_JS)
        except Exception as exc:  # noqa: BLE001
            log.warning("page inspection failed: %s", type(exc).__name__)
            return {"url": redact_url(self._safe_url()), "error": type(exc).__name__}
        data["url"] = redact_url(self._safe_url())
        data["normalized_url"] = normalize_url(self._safe_url())
        return data


# Collected in one evaluate call: cheaper and atomic against a mutating DOM.
_INSPECT_JS = """
() => {
  const text = (el) => (el.innerText || el.textContent || '').trim().slice(0, 160);
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const take = (list, n, fn) => Array.from(list).filter(vis).slice(0, n).map(fn);
  return {
    title: (document.title || '').slice(0, 300),
    lang: document.documentElement.lang || '',
    headings: take(document.querySelectorAll('h1,h2,h3'), 40, (el) => ({
      level: el.tagName.toLowerCase(), text: text(el),
    })),
    landmarks: take(
      document.querySelectorAll('header,nav,main,aside,footer,[role="banner"],[role="navigation"],[role="main"],[role="contentinfo"],[role="search"]'),
      30, (el) => el.getAttribute('role') || el.tagName.toLowerCase()
    ),
    links: take(document.querySelectorAll('a[href]'), 150, (el) => ({
      text: text(el), href: el.href,
      external: el.hostname !== location.hostname,
    })),
    buttons: take(
      document.querySelectorAll('button,[role="button"],input[type="submit"],input[type="button"]'),
      80, (el) => ({
        text: text(el) || el.value || el.getAttribute('aria-label') || '',
        type: el.getAttribute('type') || '',
        disabled: !!el.disabled,
      })
    ),
    inputs: take(
      document.querySelectorAll('input,select,textarea'), 100, (el) => {
        const id = el.id;
        const label = (id && document.querySelector(`label[for="${CSS.escape(id)}"]`));
        return {
          tag: el.tagName.toLowerCase(),
          type: el.getAttribute('type') || '',
          name: el.getAttribute('name') || '',
          label: (label ? text(label) : '') || el.getAttribute('aria-label') || '',
          placeholder: el.getAttribute('placeholder') || '',
          required: !!el.required,
          // Flags a credential field so no value is ever captured from it.
          sensitive: ['password','email','tel'].includes(el.getAttribute('type') || ''),
        };
      }
    ),
    forms: take(document.querySelectorAll('form'), 30, (f) => ({
      action: f.getAttribute('action') || '',
      method: (f.getAttribute('method') || 'get').toLowerCase(),
      fieldCount: f.querySelectorAll('input,select,textarea').length,
      hasFileUpload: !!f.querySelector('input[type="file"]'),
      hasPassword: !!f.querySelector('input[type="password"]'),
    })),
    images: take(document.querySelectorAll('img'), 80, (el) => ({
      hasAlt: el.hasAttribute('alt'),
      altEmpty: el.getAttribute('alt') === '',
      decorative: el.getAttribute('role') === 'presentation',
    })),
    // SEO fields (Step 0): same page, same evaluate call, no extra navigation.
    meta_description: (
      document.querySelector('meta[name="description"]')?.getAttribute('content') || ''
    ).slice(0, 500),
    canonical: (
      document.querySelector('link[rel="canonical"]')?.getAttribute('href') || ''
    ),
    og_title: (
      document.querySelector('meta[property="og:title"]')?.getAttribute('content') || ''
    ).slice(0, 300),
    h1_texts: take(document.querySelectorAll('h1'), 10, (el) => text(el)),
    images_missing_alt_count: document.querySelectorAll('img:not([alt])').length,
    dynamicRegions: take(
      document.querySelectorAll('canvas,video,iframe,[aria-live],svg[role="img"]'),
      30, (el) => el.tagName.toLowerCase()
    ),
    counts: {
      links: document.querySelectorAll('a[href]').length,
      buttons: document.querySelectorAll('button,[role="button"]').length,
      inputs: document.querySelectorAll('input,select,textarea').length,
      forms: document.querySelectorAll('form').length,
      iframes: document.querySelectorAll('iframe').length,
      imagesMissingAlt: document.querySelectorAll('img:not([alt])').length,
    },
  };
}
"""


def _parse_viewport(value: str) -> tuple[int, int]:
    try:
        w, _, h = str(value).lower().partition("x")
        return max(320, int(w)), max(240, int(h))
    except (ValueError, AttributeError):
        return 1440, 900


def _slug(value: str, limit: int = 80) -> str:
    out = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value)).strip("-").lower()
    return (out or "artifact")[:limit]


def _join(base: str, path: str) -> str:
    from urllib.parse import urljoin

    return urljoin(base if base.endswith("/") else base + "/", path.lstrip("/"))
