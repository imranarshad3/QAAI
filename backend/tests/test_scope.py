"""Scope guard tests. This module decides what the browser may touch."""

from __future__ import annotations

from app.browser.scope import (
    BrowserScope,
    ScopeDecision,
    check_action,
    check_navigation,
    host_matches,
    normalize_url,
)


def scope(**kw) -> BrowserScope:
    base = {"base_url": "https://app.example.com", "allowed_hosts": frozenset({"app.example.com"})}
    base.update(kw)
    return BrowserScope(**base)


# --- host matching ----------------------------------------------------------

def test_exact_host_allowed():
    assert host_matches("app.example.com", frozenset({"app.example.com"}))


def test_subdomain_of_allowlisted_host_allowed():
    assert host_matches("api.example.com", frozenset({"example.com"}))


def test_suffix_confusion_rejected():
    # 'notexample.com' must not match 'example.com'
    assert not host_matches("notexample.com", frozenset({"example.com"}))


def test_allowlisted_name_as_prefix_of_other_domain_rejected():
    # the classic bypass: example.com.evil.test
    assert not host_matches("example.com.evil.test", frozenset({"example.com"}))


def test_empty_host_rejected():
    assert not host_matches("", frozenset({"example.com"}))


# --- navigation -------------------------------------------------------------

def test_in_scope_navigation_allowed():
    assert check_navigation("https://app.example.com/login", scope()).allowed


def test_offsite_navigation_blocked():
    v = check_navigation("https://evil.test/steal", scope())
    assert v.decision is ScopeDecision.block
    assert "allowlist" in v.reason


def test_non_http_scheme_blocked():
    for url in ("file:///etc/passwd", "ftp://example.com/x", "javascript:alert(1)"):
        assert check_navigation(url, scope()).decision is ScopeDecision.block


def test_about_blank_allowed_as_inert():
    assert check_navigation("about:blank", scope()).allowed


def test_private_target_blocked_when_policy_forbids():
    s = BrowserScope(
        base_url="http://localhost:3000",
        allowed_hosts=frozenset({"localhost"}),
        allow_private_targets=False,
    )
    assert check_navigation("http://localhost:3000/", s).decision is ScopeDecision.block


def test_private_target_allowed_for_local_first_use():
    s = BrowserScope(
        base_url="http://localhost:3000",
        allowed_hosts=frozenset({"localhost"}),
        allow_private_targets=True,
    )
    assert check_navigation("http://localhost:3000/", s).allowed


def test_subresource_allowed_by_default_but_navigation_is_not():
    s = scope()
    assert check_navigation("https://cdn.other.test/a.js", s, is_subresource=True).allowed
    assert not check_navigation("https://cdn.other.test/a.js", s).allowed


def test_subresource_blocked_under_strict_policy():
    s = scope(block_subresources_off_allowlist=True)
    assert not check_navigation("https://cdn.other.test/a.js", s, is_subresource=True).allowed
    s2 = scope(
        block_subresources_off_allowlist=True,
        allowed_subresource_hosts=frozenset({"cdn.other.test"}),
    )
    assert check_navigation("https://cdn.other.test/a.js", s2, is_subresource=True).allowed


# --- actions ----------------------------------------------------------------

def test_safe_action_allowed():
    assert check_action("fill", scope()).allowed


def test_state_changing_action_needs_approval():
    assert check_action("submit", scope()).decision is ScopeDecision.needs_approval


def test_approved_action_allowed():
    assert check_action("submit", scope(approved_actions=frozenset({"submit"}))).allowed


def test_real_payment_never_allowed_even_if_approved():
    s = scope(approved_actions=frozenset({"real_payment"}))
    assert check_action("real_payment", s).decision is ScopeDecision.block


def test_unknown_action_blocked():
    assert check_action("exfiltrate", scope()).decision is ScopeDecision.block


def test_click_on_delete_control_needs_approval():
    v = check_action("click", scope(), target_label="Delete account")
    assert v.decision is ScopeDecision.needs_approval


def test_click_on_ordinary_control_allowed():
    assert check_action("click", scope(), target_label="Sign in").allowed


def test_approved_risky_click_allowed():
    s = scope(approved_actions=frozenset({"click_risky"}))
    assert check_action("click", s, target_label="Delete account").allowed


# --- url normalization ------------------------------------------------------

def test_normalize_dedupes_equivalent_urls():
    a = normalize_url("https://App.Example.com:443/path/?b=2#frag")
    b = normalize_url("https://app.example.com/path?b=2")
    assert a == b


def test_normalize_keeps_distinct_queries_distinct():
    assert normalize_url("https://x.test/a?p=1") != normalize_url("https://x.test/a?p=2")
