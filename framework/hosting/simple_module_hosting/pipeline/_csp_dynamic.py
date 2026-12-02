"""Per-response evaluation of module CSP providers and request sources (#434, #1357).

``register_csp_sources`` runs before DB settings hydrate, so origins that come
from a setting or depend on the current request are declared as providers
(``registry.add_provider(fn)``) or added on ``request`` via ``add_csp_source``
/ ``add_csp_sources`` and evaluated here on each response. The finished policy
is cached by the *value* the providers and request contribute, so a settings
edit or per-resource origin changes the key on the next response without any
invalidation wiring.

Fail closed: a provider that raises, or a pair that fails the same validation
``CspSourceRegistry.add`` applies, contributes nothing — the static policy
still ships. Each distinct failure is logged once per process.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable, Iterable
from typing import Any, Literal

from simple_module_core.web.csp import CspProvider, CspSourceRegistry, is_valid_source
from starlette.requests import Request
from starlette.types import Scope

logger = logging.getLogger(__name__)

_CACHE_MAX = 32
_LOGGED_MAX = 256

_ProviderCallMode = Literal["app", "app_request", "app_kw_request"]


def _provider_call_mode(provider: CspProvider) -> _ProviderCallMode:
    """Inspect ``provider`` once to decide whether it accepts ``request``.

    Two required positional parameters, an optional second parameter
    ``request=None``, or a required keyword-only ``request`` parameter opt into
    receiving the current :class:`~starlette.requests.Request`. A second
    parameter with any other name or a non-``None`` default, and any
    keyword-only ``request`` with a bound/default value (e.g.
    ``functools.partial(fn, request=...)``), keep the legacy ``provider(app)``
    call.
    """
    try:
        params = list(inspect.signature(provider).parameters.values())
    except (ValueError, TypeError):
        return "app"
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) >= 2:
        second = positional[1]
        if second.default is inspect.Parameter.empty or (
            second.name == "request" and second.default is None
        ):
            return "app_request"
    for p in params:
        if (
            p.kind is inspect.Parameter.KEYWORD_ONLY
            and p.name == "request"
            and p.default is inspect.Parameter.empty
        ):
            return "app_kw_request"
    return "app"


class DynamicCsp:
    """Builds the CSP for one response from a static base plus dynamic sources."""

    def __init__(self, base: str, registry: CspSourceRegistry) -> None:
        self.base = base
        self._registry = registry
        self._providers: tuple[
            tuple[Callable[..., Iterable[tuple[str, str]]], _ProviderCallMode], ...
        ] = tuple((provider, _provider_call_mode(provider)) for provider in registry.providers)
        self._needs_request = any(mode != "app" for _, mode in self._providers)
        self._cache: dict[frozenset[tuple[str, str]], str] = {}
        self._logged: set[str] = set()

    @property
    def has_providers(self) -> bool:
        return bool(self._providers)

    def policy_for(
        self,
        app: Any,
        *,
        scope: Scope | None = None,
        extra: Iterable[tuple[str, str]] | None = None,
    ) -> str:
        request = Request(scope) if scope is not None and self._needs_request else None
        pairs = frozenset(self._collect(app, request=request, extra=extra))
        if not pairs:
            return self.base
        policy = self._cache.get(pairs)
        if policy is None:
            if len(self._cache) >= _CACHE_MAX:
                self._cache.clear()
            # Sorted so the clause order is stable for a given set of pairs.
            try:
                policy = self._registry.extend_policy(self.base, extra=sorted(pairs))
            except Exception as exc:
                # Last line of the fail-closed guarantee: this runs inside the
                # response for every page, so a bug here must cost the extra
                # origins, never the response.
                self._warn_once(
                    f"build:{type(exc).__name__}:{exc}",
                    "CSP provider policy build failed (%r); serving the static policy",
                    exc,
                )
                return self.base
            self._cache[pairs] = policy
        return policy

    def _collect(
        self,
        app: Any,
        *,
        request: Request | None = None,
        extra: Iterable[tuple[str, str]] | None = None,
    ) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for provider, mode in self._providers:
            name = getattr(provider, "__qualname__", repr(provider))
            try:
                if mode == "app_request":
                    pairs = list(provider(app, request))
                elif mode == "app_kw_request":
                    pairs = list(provider(app, request=request))
                else:
                    pairs = list(provider(app))
            except Exception as exc:
                self._warn_once(
                    f"{name}:{type(exc).__name__}:{exc}",
                    "CSP provider %s raised %r; its sources are skipped",
                    name,
                    exc,
                )
                continue
            self._append_valid(out, name, pairs)
        if extra is not None:
            try:
                extra_pairs = list(extra)
            except Exception as exc:
                self._warn_once(
                    f"request:{type(exc).__name__}:{exc}",
                    "Per-request CSP sources raised %r; skipped",
                    exc,
                )
            else:
                self._append_valid(out, "request", extra_pairs)
        return out

    def _append_valid(
        self,
        out: list[tuple[str, str]],
        source_name: str,
        pairs: list[Any],
    ) -> None:
        for pair in pairs:
            if (
                isinstance(pair, tuple)
                and len(pair) == 2
                and isinstance(pair[0], str)
                and isinstance(pair[1], str)
                and is_valid_source(pair[0], pair[1])
            ):
                out.append((pair[0], pair[1].strip()))
            else:
                self._warn_once(
                    f"{source_name}:{pair!r}",
                    "CSP provider %s returned invalid pair %r; dropped",
                    source_name,
                    pair,
                )

    def _warn_once(self, key: str, msg: str, *args: object) -> None:
        if key in self._logged:
            return
        if len(self._logged) >= _LOGGED_MAX:
            self._logged.clear()
        self._logged.add(key)
        logger.warning(msg, *args)
