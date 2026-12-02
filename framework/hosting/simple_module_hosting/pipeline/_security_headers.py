"""Security response headers and per-request CSP nonces."""

from __future__ import annotations

import secrets

from simple_module_core.web.csp import REQUEST_CSP_SOURCES_STATE_KEY, CspSourceRegistry
from starlette.datastructures import MutableHeaders
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from simple_module_hosting.auth.token_guard import (
    SIGNED_URL_HEADERS_STATE_KEY,
    SIGNED_URL_RESPONSE_HEADERS,
)
from simple_module_hosting.pipeline._csp_dynamic import DynamicCsp

_SCOPE_HTTP = "http"
_MSG_RESPONSE_START = "http.response.start"

# Security response header names
_HEADER_CSP = "Content-Security-Policy"
_HEADER_CSP_BYTES = b"content-security-policy"
_HEADER_HSTS = "Strict-Transport-Security"
_HEADER_REFERRER_POLICY = "Referrer-Policy"

# Security response header values
_XCTO_NOSNIFF = "nosniff"
_XFO_SAMEORIGIN = "SAMEORIGIN"
# OWASP/MDN now recommend disabling the legacy XSS auditor — older
# browser implementations introduced reflected-XSS vectors of their own.
# Production CSP authorizes scripts with a per-request nonce.
_XXSS_DISABLED = "0"
_HTTP_NOT_MODIFIED = 304
_REFERRER_STRICT_ORIGIN = "strict-origin-when-cross-origin"


_ENFORCING_CSP_DIRECTIVES = frozenset(
    {
        b"default-src",
        b"script-src",
        b"script-src-elem",
        b"script-src-attr",
        b"style-src",
        b"style-src-elem",
        b"style-src-attr",
        b"img-src",
        b"font-src",
        b"connect-src",
        b"media-src",
        b"object-src",
        b"frame-src",
        b"child-src",
        b"worker-src",
        b"manifest-src",
        b"base-uri",
        b"form-action",
        b"frame-ancestors",
        b"sandbox",
        b"upgrade-insecure-requests",
        b"trusted-types",
        b"fenced-frame-src",
    }
)


def _is_valid_csp_bytes(part: bytes) -> bool:
    return all(0x20 <= b <= 0x7E or b in (0x09, 0x0A, 0x0C, 0x0D) for b in part)


def _has_csp_directive(value: bytes) -> bool:
    """Return True if a serialized CSP header carries a recognized enforcing directive."""
    for policy in value.split(b","):
        seen: set[bytes] = set()
        for part in policy.split(b";"):
            if not _is_valid_csp_bytes(part):
                continue
            tokens = part.split()
            if not tokens:
                continue
            name = tokens[0].lower()
            if name in seen:
                continue
            seen.add(name)
            if name in _ENFORCING_CSP_DIRECTIVES:
                return True
            if name == b"require-trusted-types-for" and b"'script'" in tokens[1:]:
                return True
    return False


class SecurityHeadersMiddleware:
    """Add security headers to every response.

    ``content_security_policy`` and ``strict_transport_security`` accept a
    string to override the defaults, or ``None`` to suppress that header
    (useful in development when Vite's HMR client loads cross-origin scripts,
    or behind plain-HTTP loopbacks where HSTS would lock users out).
    """

    DEFAULT_CSP = (
        "default-src 'self'; "
        # The request nonce is inserted after static/dynamic sources are merged.
        # 'wasm-unsafe-eval' lets WebAssembly compile (see worker-src below)
        # without re-allowing JavaScript eval.
        "script-src 'self' 'strict-dynamic' 'wasm-unsafe-eval'; "
        "script-src-elem 'self' 'strict-dynamic'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "img-src 'self' data: blob:; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "connect-src 'self'; "
        # Allow blob: workers — MapLibre, comlink, web-tree-sitter and most
        # WASM libs ship their worker as a Blob URL. `child-src` is the
        # legacy fallback some browsers consult before `worker-src`.
        "worker-src 'self' blob:; "
        "child-src 'self' blob:; "
        "frame-ancestors 'self'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    _DEFAULT_HSTS = "max-age=31536000; includeSubDomains"

    @staticmethod
    def dev_csp(vite_dev_url: str) -> str:
        """Build a dev CSP that whitelists the Vite dev server.

        In development the browser fetches ``@vite/client``, ``main.tsx``, and
        React Refresh from the Vite origin (default ``http://localhost:5050``),
        and opens a WebSocket there for HMR. Those fail under the prod CSP,
        so we allow scripts, styles, fonts and images from that origin,
        plus connections to it (including the ``ws://`` equivalent for HMR).
        """
        ws_url = vite_dev_url.replace("http://", "ws://").replace("https://", "wss://")
        return (
            "default-src 'self'; "
            f"script-src 'self' 'unsafe-inline' 'unsafe-eval' {vite_dev_url}; "
            f"script-src-elem 'self' 'unsafe-inline' {vite_dev_url}; "
            f"style-src 'self' 'unsafe-inline' https://fonts.googleapis.com {vite_dev_url}; "
            f"img-src 'self' data: blob: {vite_dev_url}; "
            f"font-src 'self' https://fonts.gstatic.com data: {vite_dev_url}; "
            f"connect-src 'self' {vite_dev_url} {ws_url}; "
            "worker-src 'self' blob:; "
            "child-src 'self' blob:; "
            "frame-ancestors 'self'; "
            "base-uri 'self'; "
            "form-action 'self'"
        )

    def __init__(
        self,
        app: ASGIApp,
        *,
        content_security_policy: str | None = DEFAULT_CSP,
        strict_transport_security: str | None = _DEFAULT_HSTS,
        csp_registry: CspSourceRegistry | None = None,
    ) -> None:
        self.app = app
        self.csp = content_security_policy
        self.hsts = strict_transport_security
        self._csp_registry = csp_registry
        self._always_headers = (
            (b"x-content-type-options", _XCTO_NOSNIFF.encode("latin-1")),
            (b"x-xss-protection", _XXSS_DISABLED.encode("latin-1")),
        )
        self._xfo_header = (b"x-frame-options", _XFO_SAMEORIGIN.encode("latin-1"))
        self._static_headers = (*self._always_headers, self._xfo_header)
        self._always_names = frozenset(name for name, _ in self._always_headers)
        self._static_names = frozenset(name for name, _ in self._static_headers)
        # Providers (settings- or request-driven origins, #434, #1357) and
        # per-response request sources are evaluated on http.response.start;
        # when neither is present, the precomputed string above is used as-is.
        self._dynamic = (
            DynamicCsp(
                content_security_policy,
                csp_registry if csp_registry is not None else CspSourceRegistry(),
            )
            if content_security_policy
            else None
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != _SCOPE_HTTP:
            await self.app(scope, receive, send)
            return

        nonce = secrets.token_urlsafe(16)
        scope.setdefault("state", {})["csp_nonce"] = nonce
        exemption = (
            self._csp_registry.exemption_for(get_route_path(scope))
            if self._csp_registry is not None
            else None
        )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == _MSG_RESPONSE_START:
                is_not_modified = message.get("status") == _HTTP_NOT_MODIFIED
                # Materialize once: ASGI headers may be a one-shot iterable.
                incoming = tuple(message.get("headers", ()))
                has_response_csp = any(
                    name.lower() == _HEADER_CSP_BYTES and _has_csp_directive(value)
                    for name, value in incoming
                )
                # Only honor a prefix exemption when the response supplies its
                # own CSP (or on 304, which refreshes a cached 200's headers):
                # framework error pages (e.g. HTML 404s) under an exempt prefix
                # keep the host's CSP and framing defaults.
                exempt_active = exemption is not None and (has_response_csp or is_not_modified)
                skip_xfo = exempt_active and exemption.exempt_frame_options
                # On a CSP-less 304 under exempt_frame_options, strip any
                # downstream X-Frame-Options too so the cache keeps the stored
                # 200's framing policy rather than replacing it.
                strip_xfo = not skip_xfo or (is_not_modified and not has_response_csp)
                drop_invalid_304_csp = (
                    exemption is not None and is_not_modified and not has_response_csp
                )
                replace_names = self._static_names if strip_xfo else self._always_names
                if drop_invalid_304_csp:
                    replace_names = replace_names | {_HEADER_CSP_BYTES}
                static_headers = self._always_headers if skip_xfo else self._static_headers
                # Build a fresh list: the app's own list (or tuple) is never mutated.
                raw = [h for h in incoming if h[0].lower() not in replace_names]
                raw.extend(static_headers)
                message["headers"] = raw
                headers = MutableHeaders(raw=raw)
                # A 304 refreshes the cached response's headers: adding the default
                # there would replace a stricter policy the cached 200 carried.
                if not is_not_modified:
                    headers.setdefault(_HEADER_REFERRER_POLICY, _REFERRER_STRICT_ORIGIN)
                if (scope.get("state") or {}).get(SIGNED_URL_HEADERS_STATE_KEY):
                    for header_name, header_value in SIGNED_URL_RESPONSE_HEADERS.items():
                        headers[header_name] = header_value
                # A 304 refreshes the cached response's headers: a new nonce there
                # would no longer match the cached body, so keep the cached CSP.
                if not exempt_active and self.csp and not is_not_modified:
                    # Separate policies intersect, so a response's own policy is
                    # kept beside the app policy: it can tighten a page (#870) but
                    # never relax default-src or frame-ancestors.
                    dyn = self._dynamic
                    request_sources = (scope.get("state") or {}).get(REQUEST_CSP_SOURCES_STATE_KEY)
                    if dyn is not None and (dyn.has_providers or request_sources is not None):
                        policy = dyn.policy_for(
                            scope.get("app"),
                            scope=scope,
                            extra=request_sources,
                        )
                    else:
                        policy = self.csp
                    policy = policy.replace("'strict-dynamic'", f"'nonce-{nonce}' 'strict-dynamic'")
                    if _HEADER_CSP in headers:
                        headers.append(_HEADER_CSP, policy)
                    else:
                        headers[_HEADER_CSP] = policy
                if self.hsts:
                    headers[_HEADER_HSTS] = self.hsts
            await send(message)

        await self.app(scope, receive, send_with_headers)
