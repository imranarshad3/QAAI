"""Scope enforcement for every browser navigation, redirect and subresource.

SECURITY_AND_SAFETY.md §1/§2. One module decides what the runner may touch, so
navigation, redirect handling and request interception share identical rules.
A scope is frozen into a run's `scope_snapshot` at creation and never read from
AI output (§6: "Do not let AI output change allowlists or security settings").
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse, urlunparse

# Actions permitted without per-action approval (BROWSER_AUTOMATION.md "Safe defaults").
SAFE_ACTIONS = frozenset({
    "navigate", "click", "fill", "select", "check", "uncheck", "press", "hover",
    "wait_for", "assert_visible", "assert_text", "assert_url", "assert_not_visible",
    "screenshot", "visual_check", "scroll", "manual",
})

# Actions that may create, modify, publish or send. Blocked unless approved.
APPROVAL_REQUIRED_ACTIONS = frozenset({
    "submit", "upload", "delete", "publish", "invite", "purchase", "transfer",
    "send", "pay", "subscribe", "confirm_destructive", "change_settings",
    "load_test", "stress_test",
})

# Never performed, approved or not, in an ordinary QA run.
ALWAYS_BLOCKED_ACTIONS = frozenset({"real_payment", "real_transaction"})

# Text on a control that suggests a real-world side effect. Clicking these needs
# approval even though "click" is otherwise a safe action.
RISKY_CONTROL_HINTS = (
    "delete", "remove", "destroy", "pay", "purchase", "buy", "checkout", "order",
    "subscribe", "publish", "send", "invite", "transfer", "withdraw", "deposit",
    "cancel account", "close account", "deactivate", "wipe", "reset all",
    "confirm payment", "place order", "submit payment",
)

# Schemes that could reach a non-HTTP resource or local file.
ALLOWED_SCHEMES = frozenset({"http", "https"})


class ScopeDecision(StrEnum):
    allow = "allow"
    block = "block"
    needs_approval = "needs_approval"


@dataclass(slots=True)
class ScopeVerdict:
    decision: ScopeDecision
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision is ScopeDecision.allow


@dataclass(slots=True)
class BrowserScope:
    """Frozen, approved limits for one run or exploration."""

    base_url: str
    allowed_hosts: frozenset[str] = field(default_factory=frozenset)
    max_pages: int = 25
    max_depth: int = 3
    timeout_s: int = 900
    # Per-run opt-in for state-changing actions the user explicitly approved.
    approved_actions: frozenset[str] = field(default_factory=frozenset)
    # Local targets are normal for local-first use but must be deliberate.
    allow_private_targets: bool = True
    # Subresource hosts (CDNs, fonts) that may load but never be navigated to.
    allowed_subresource_hosts: frozenset[str] = field(default_factory=frozenset)
    block_subresources_off_allowlist: bool = False

    @classmethod
    def from_environment(
        cls,
        base_url: str,
        allowed_hosts: list[str] | None = None,
        **overrides: Any,
    ) -> BrowserScope:
        hosts = {h.strip().lower().lstrip(".") for h in (allowed_hosts or []) if h.strip()}
        base_host = host_of(base_url)
        if base_host:
            hosts.add(base_host)
        return cls(base_url=base_url, allowed_hosts=frozenset(hosts), **overrides)

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "allowed_hosts": sorted(self.allowed_hosts),
            "max_pages": self.max_pages,
            "max_depth": self.max_depth,
            "timeout_s": self.timeout_s,
            "approved_actions": sorted(self.approved_actions),
            "allow_private_targets": self.allow_private_targets,
            "allowed_subresource_hosts": sorted(self.allowed_subresource_hosts),
            "block_subresources_off_allowlist": self.block_subresources_off_allowlist,
        }

    @classmethod
    def from_snapshot(cls, data: dict[str, Any]) -> BrowserScope:
        return cls(
            base_url=data.get("base_url", ""),
            allowed_hosts=frozenset(data.get("allowed_hosts", [])),
            max_pages=int(data.get("max_pages", 25)),
            max_depth=int(data.get("max_depth", 3)),
            timeout_s=int(data.get("timeout_s", 900)),
            approved_actions=frozenset(data.get("approved_actions", [])),
            allow_private_targets=bool(data.get("allow_private_targets", True)),
            allowed_subresource_hosts=frozenset(data.get("allowed_subresource_hosts", [])),
            block_subresources_off_allowlist=bool(
                data.get("block_subresources_off_allowlist", False)
            ),
        )


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def host_matches(host: str, allowed: frozenset[str]) -> bool:
    """Exact host match, or a subdomain of an allowlist entry.

    `example.com` admits `app.example.com` but never `notexample.com` or
    `example.com.evil.test`.
    """
    host = (host or "").lower().rstrip(".")
    if not host:
        return False
    for entry in allowed:
        entry = entry.lower().lstrip("*").lstrip(".").rstrip(".")
        if not entry:
            continue
        if host == entry or host.endswith("." + entry):
            return True
    return False


def _is_private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return (
        addr.is_private or addr.is_loopback or addr.is_link_local
        or addr.is_reserved or addr.is_multicast or addr.is_unspecified
    )


def resolves_to_private(host: str) -> bool:
    """True if any resolved address is private/loopback/link-local.

    Checking every answer blocks DNS entries that mix a public and a private
    address to smuggle an internal target past a hostname allowlist.
    """
    if not host:
        return True
    try:
        if _is_private_ip(host):
            return True
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        # Unresolvable: treat as unsafe rather than guessing.
        return True
    return any(_is_private_ip(info[4][0]) for info in infos)


def normalize_url(url: str, *, drop_fragment: bool = True) -> str:
    """Canonical form for dedupe: lowercase host, no default port, no fragment."""
    try:
        parts = urlparse(url)
    except ValueError:
        return url
    host = (parts.hostname or "").lower()
    if parts.port and not (
        (parts.scheme == "http" and parts.port == 80)
        or (parts.scheme == "https" and parts.port == 443)
    ):
        host = f"{host}:{parts.port}"
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"
    return urlunparse((
        parts.scheme.lower(), host, path, "", parts.query, "" if drop_fragment else parts.fragment
    ))


def check_navigation(url: str, scope: BrowserScope, *,
                     is_subresource: bool = False) -> ScopeVerdict:
    """Decide whether the runner may fetch `url`.

    Called for the initial navigation, for every redirect hop, and for
    subresources, so a redirect cannot escape the allowlist.
    """
    if not url:
        return ScopeVerdict(ScopeDecision.block, "Empty URL.")

    try:
        parts = urlparse(url)
    except ValueError:
        return ScopeVerdict(ScopeDecision.block, "URL could not be parsed.")

    scheme = (parts.scheme or "").lower()
    if scheme in ("about", "blob", "data"):
        # Playwright's own blank/data pages are inert and never network-bound.
        if url in ("about:blank", "about:srcdoc"):
            return ScopeVerdict(ScopeDecision.allow, "Inert browser page.")
        if is_subresource:
            return ScopeVerdict(ScopeDecision.allow, "Inline resource.")
        return ScopeVerdict(ScopeDecision.block, f"Scheme '{scheme}' is not navigable.")

    if scheme not in ALLOWED_SCHEMES:
        return ScopeVerdict(
            ScopeDecision.block, f"Scheme '{scheme or 'none'}' is not permitted; use http or https."
        )

    host = (parts.hostname or "").lower()
    if not host:
        return ScopeVerdict(ScopeDecision.block, "URL has no hostname.")

    allowed_here = scope.allowed_hosts
    if is_subresource:
        if not scope.block_subresources_off_allowlist:
            # Third-party assets normally must load or pages render wrongly.
            return ScopeVerdict(ScopeDecision.allow, "Subresource allowed by policy.")
        allowed_here = scope.allowed_hosts | scope.allowed_subresource_hosts

    if not host_matches(host, allowed_here):
        return ScopeVerdict(
            ScopeDecision.block,
            f"Host '{host}' is not in the approved allowlist for this run.",
        )

    # Allowlisted hostname is necessary but not sufficient: confirm where it points.
    if not scope.allow_private_targets and resolves_to_private(host):
        return ScopeVerdict(
            ScopeDecision.block,
            f"Host '{host}' resolves to a private or loopback address, which this "
            "policy does not permit.",
        )

    return ScopeVerdict(ScopeDecision.allow, "Within approved scope.")


def check_action(action: str, scope: BrowserScope, *, target_label: str = "") -> ScopeVerdict:
    """Decide whether an action may run, needs approval, or is refused outright."""
    act = (action or "").strip().lower()
    if not act:
        return ScopeVerdict(ScopeDecision.block, "Empty action.")

    if act in ALWAYS_BLOCKED_ACTIONS:
        return ScopeVerdict(
            ScopeDecision.block,
            "Real payments and transactions are never performed in a QA run.",
        )

    if act in APPROVAL_REQUIRED_ACTIONS:
        if act in scope.approved_actions:
            return ScopeVerdict(ScopeDecision.allow, f"Action '{act}' was explicitly approved.")
        return ScopeVerdict(
            ScopeDecision.needs_approval,
            f"Action '{act}' may change state or cause an external side effect, "
            "so it needs explicit approval.",
        )

    if act not in SAFE_ACTIONS:
        return ScopeVerdict(ScopeDecision.block, f"Action '{act}' is not supported.")

    # A safe action aimed at a dangerous-looking control still needs a human.
    label = (target_label or "").lower()
    if act == "click" and label:
        for hint in RISKY_CONTROL_HINTS:
            if hint in label:
                if (f"click:{hint}" in scope.approved_actions
                        or "click_risky" in scope.approved_actions):
                    return ScopeVerdict(ScopeDecision.allow, "Risky click was approved.")
                return ScopeVerdict(
                    ScopeDecision.needs_approval,
                    f"The control '{target_label}' looks like it performs '{hint}', "
                    "so clicking it needs explicit approval.",
                )

    return ScopeVerdict(ScopeDecision.allow, "Safe action.")
