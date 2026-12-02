"""Modules can extend the host Content-Security-Policy with extra origins.

Found in the field: the pagebuilder module's editor loads a stylesheet from
``rsms.me``, which the framework CSP blocks — and there was no way for the
module (or the host) to declare that origin short of patching the installed
package. ``register_csp_sources`` closes that gap the same way
``register_public_routes`` does for auth exemptions.
"""

from __future__ import annotations

import pytest
from simple_module_core import (
    ModuleBase,
    ModuleMeta,
    add_csp_source,
    add_csp_sources,
    get_csp_sources,
)
from simple_module_core.web.csp import (
    CspPrefixExemption,
    CspSourceError,
    CspSourceRegistry,
    is_valid_source,
)
from starlette.requests import Request

_POLICY = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:"
)


class TestRegistry:
    def test_extends_existing_directive(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        out = reg.extend_policy(_POLICY)
        assert (
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://rsms.me" in out
        )

    def test_duplicate_and_already_present_sources_are_not_repeated(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        reg.add("style-src", "https://rsms.me")
        reg.add("style-src", "https://fonts.googleapis.com")  # already in the policy
        out = reg.extend_policy(_POLICY)
        assert out.count("https://rsms.me") == 1
        assert out.count("https://fonts.googleapis.com") == 1

    def test_missing_directive_gets_self_plus_source(self) -> None:
        """A brand-new clause must keep 'self', or it would *narrow* the policy:
        without the clause the browser falls back to default-src 'self'."""
        reg = CspSourceRegistry()
        reg.add("connect-src", "https://api.example.com")
        out = reg.extend_policy(_POLICY)
        assert "connect-src 'self' https://api.example.com" in out

    def test_missing_elem_directive_inherits_its_fallback_clause(self) -> None:
        """style-src-elem falls back to style-src (not default-src): a fresh
        clause must inherit style-src's sources, or creating it would silently
        drop 'unsafe-inline' and the font origins from element styles."""
        reg = CspSourceRegistry()
        reg.add("style-src-elem", "https://rsms.me")
        out = reg.extend_policy(_POLICY)
        assert (
            "style-src-elem 'self' 'unsafe-inline' https://fonts.googleapis.com https://rsms.me"
            in out
        )

    def test_empty_registry_returns_policy_unchanged(self) -> None:
        reg = CspSourceRegistry()
        assert reg.extend_policy(_POLICY) == _POLICY
        assert not reg

    def test_unknown_directive_rejected(self) -> None:
        reg = CspSourceRegistry()
        with pytest.raises(CspSourceError, match="directive"):
            reg.add("script-src-attr; evil", "https://x.example")

    def test_injection_shaped_sources_rejected(self) -> None:
        reg = CspSourceRegistry()
        for bad in (
            "https://x; script-src *",
            "https://x 'unsafe-eval'",
            "",
            "'*'",
            "https://a.example,https://b.example",  # comma would smuggle a 2nd policy
            "*.",  # wildcard with no host
        ):
            with pytest.raises(CspSourceError):
                reg.add("style-src", bad)

    def test_base_directive_extras_reach_existing_elem_clause(self) -> None:
        """`script-src-elem` shadows `script-src` once present: without the
        mirror, a module's script-src origin never reaches <script> elements —
        the very load it declared the origin for."""
        reg = CspSourceRegistry()
        reg.add("script-src", "https://cdn.example.com")
        policy = "default-src 'self'; script-src 'self'; script-src-elem 'self' 'unsafe-inline'"
        out = reg.extend_policy(policy)
        assert "script-src 'self' https://cdn.example.com" in out
        assert "script-src-elem 'self' 'unsafe-inline' https://cdn.example.com" in out

    def test_child_src_extras_reach_existing_frame_and_worker_clauses(self) -> None:
        """`frame-src` and `worker-src` shadow `child-src` once present (the
        host default policy ships both): without the mirror, a module's
        child-src origin would never apply to frames or workers — the loads
        the fallback chain says child-src governs."""
        reg = CspSourceRegistry()
        reg.add("child-src", "https://embed.example")
        policy = "default-src 'self'; frame-src 'self'; worker-src 'self' blob:"
        out = reg.extend_policy(policy)
        assert "frame-src 'self' https://embed.example" in out
        assert "worker-src 'self' blob: https://embed.example" in out
        assert "child-src 'self' https://embed.example" in out  # new clause, seeded


class TestHook:
    def test_register_csp_sources_is_a_noop_by_default(self) -> None:
        class Quiet(ModuleBase):
            meta = ModuleMeta(name="Quiet")

        reg = CspSourceRegistry()
        Quiet().register_csp_sources(reg)
        assert not reg


class TestProviders:
    """Settings-driven origins (#434): providers run per response, not at boot."""

    def test_add_provider_registers_without_static_sources(self) -> None:
        reg = CspSourceRegistry()

        def provider(app):
            return [("img-src", "https://tiles.example")]

        reg.add_provider(provider)
        assert reg.providers == (provider,)
        # A provider is not a static source: the boot-time policy is unchanged.
        assert reg.extend_policy(_POLICY) == _POLICY

    def test_providers_is_read_only(self) -> None:
        reg = CspSourceRegistry()
        assert reg.providers == ()
        assert isinstance(reg.providers, tuple)

    def test_is_valid_source_matches_add_validation(self) -> None:
        assert is_valid_source("img-src", "https://tiles.example")
        assert not is_valid_source("default-src", "https://tiles.example")
        assert not is_valid_source("img-src", "https://x; script-src *")
        assert not is_valid_source("img-src", "")

    def test_extend_policy_with_extra_pairs(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        out = reg.extend_policy(_POLICY, extra=[("connect-src", "https://api.example")])
        assert "https://rsms.me" in out
        assert "connect-src 'self' https://api.example" in out

    def test_extra_pairs_do_not_mutate_the_registry(self) -> None:
        reg = CspSourceRegistry()
        reg.extend_policy(_POLICY, extra=[("connect-src", "https://api.example")])
        assert not reg
        assert reg.extend_policy(_POLICY) == _POLICY

    def test_extra_pairs_are_deduplicated_against_static_and_policy(self) -> None:
        reg = CspSourceRegistry()
        reg.add("style-src", "https://rsms.me")
        out = reg.extend_policy(
            _POLICY,
            extra=[("style-src", "https://rsms.me"), ("style-src", "https://fonts.googleapis.com")],
        )
        assert out.count("https://rsms.me") == 1
        assert out.count("https://fonts.googleapis.com") == 1


@pytest.mark.parametrize(
    "source",
    [
        "https://ex\u00e4mple.com",
        "https://x.example\x00",
        "https://x\x7f.example",
        "https://a\u2028b",
    ],
)
def test_source_must_be_printable_ascii(source) -> None:
    # The header is latin-1 encoded and h11 rejects control bytes, so anything
    # outside printable ASCII would fail at send time on every response.
    assert not is_valid_source("img-src", source)
    with pytest.raises(CspSourceError):
        CspSourceRegistry().add("img-src", source)


class TestExemptPrefixes:
    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "/",
            "p/",
            "/p/../q",
            "/p/./q",
            "/p?a=1",
            "/p#frag",
            "/p//q",
            "/p\\q",
            "/p /q",
            "/p\n/q",
        ],
    )
    def test_invalid_prefixes_rejected(self, bad: str) -> None:
        with pytest.raises(CspSourceError):
            CspSourceRegistry().exempt_prefix(bad)

    def test_trailing_slash_prefix_matches_children_only(self) -> None:
        reg = CspSourceRegistry()
        reg.exempt_prefix("/p/")
        assert reg.exempt_prefixes == (CspPrefixExemption("/p/", False),)
        assert reg.exemption_for("/p/123") == CspPrefixExemption("/p/", False)
        assert reg.exemption_for("/p/123/index.html") == CspPrefixExemption("/p/", False)
        assert reg.exemption_for("/p/") == CspPrefixExemption("/p/", False)
        assert reg.exemption_for("/p") is None
        assert reg.exemption_for("/public") is None
        assert reg.exemption_for("/p/../admin") is None
        assert reg.exemption_for("/p//admin") is None

    def test_bare_prefix_matches_segment_boundary(self) -> None:
        reg = CspSourceRegistry()
        reg.exempt_prefix("/p", exempt_frame_options=True)
        assert reg.exemption_for("/p") == CspPrefixExemption("/p", True)
        assert reg.exemption_for("/p/") == CspPrefixExemption("/p", True)
        assert reg.exemption_for("/p/123") == CspPrefixExemption("/p", True)
        assert reg.exemption_for("/public") is None
        assert reg.exemption_for("/p/../admin") is None

    def test_duplicate_prefix_merges_exempt_frame_options(self) -> None:
        reg = CspSourceRegistry()
        reg.exempt_prefix("/p/")
        reg.exempt_prefix("/p/", exempt_frame_options=True)
        assert reg.exempt_prefixes == (CspPrefixExemption("/p/", True),)
        assert reg.exemption_for("/p/1") == CspPrefixExemption("/p/", True)


class TestRequestCspHelpers:
    """Per-response CSP helpers stored on request.state (#1357)."""

    @staticmethod
    def _fake_request() -> Request:
        return Request({"type": "http", "headers": []})

    def test_add_csp_source_stores_and_deduplicates(self) -> None:
        req = self._fake_request()
        assert get_csp_sources(req) == ()
        add_csp_source(req, "img-src", "https://tiles.example")
        add_csp_source(req, "img-src", " https://tiles.example ")
        add_csp_source(req, "connect-src", "https://api.example")
        assert get_csp_sources(req) == (
            ("img-src", "https://tiles.example"),
            ("connect-src", "https://api.example"),
        )

    def test_add_csp_sources_is_atomic_on_validation_error(self) -> None:
        req = self._fake_request()
        with pytest.raises(CspSourceError):
            add_csp_sources(
                req,
                [
                    ("img-src", "https://good.example"),
                    ("img-src", "https://bad.example; script-src *"),
                ],
            )
        assert get_csp_sources(req) == ()

    @pytest.mark.parametrize(
        ("directive", "source"),
        [
            ("default-src", "https://evil.example"),
            ("frame-ancestors", "https://evil.example"),
            ("img-src", "https://tiles.example\r\nX-Injected: 1"),
            ("img-src", "https://tiles.example\n"),
            ("img-src", "\rhttps://tiles.example"),
            ("img-src", "https://tiles.example; script-src *"),
            ("img-src", "https://a.example https://b.example"),
            ("img-src", ""),
        ],
    )
    def test_invalid_pairs_rejected(self, directive: str, source: str) -> None:
        req = self._fake_request()
        assert not is_valid_source(directive, source)
        with pytest.raises(CspSourceError):
            add_csp_source(req, directive, source)
        assert get_csp_sources(req) == ()
