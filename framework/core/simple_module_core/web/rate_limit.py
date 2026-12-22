"""Rate-limit primitives shared by the host's request guards.

Two pieces, both free of Starlette/Redis so any layer can use them:

* :func:`parse_rate` turns ``"120/minute"`` into a :class:`RateSpec`.
* :class:`InProcessWindowStore` is the fixed-window counter the host falls back
  to when no Redis is configured. Its counters live in one worker process, so a
  multi-worker deployment multiplies the effective limit by the worker count.

The Redis-backed store lives in ``simple_module_hosting`` (it owns the
connection); both implement :class:`WindowStore`.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from simple_module_core.web.path_rules import KIND_EXACT, KIND_PREFIX, KIND_REGEX, PathRuleSet

__all__ = [
    "RATE_LIMITED_DETAIL",
    "InProcessWindowStore",
    "RateKey",
    "RateLimitError",
    "RateLimitRegistry",
    "RateLimitRule",
    "RateSpec",
    "WindowResult",
    "WindowStore",
    "parse_rate",
]

#: The ``detail`` of every 429 the framework sends. Browsers get translated page copy.
RATE_LIMITED_DETAIL = "Too many requests. Please slow down and try again shortly."

_PERIODS = {
    "second": 1,
    "sec": 1,
    "s": 1,
    "minute": 60,
    "min": 60,
    "m": 60,
    "hour": 3600,
    "h": 3600,
    "day": 86400,
    "d": 86400,
}
_RATE_RE = re.compile(r"^\s*(\d+)\s*/\s*(?:(\d+)\s*)?([a-z]+?)s?\s*$", re.IGNORECASE)
_OFF_WORDS = frozenset({"", "off", "none", "false", "disabled", "0"})


class RateLimitError(ValueError):
    """A rate string that is not ``<count>/<period>``."""


@dataclass(frozen=True, slots=True)
class RateSpec:
    """``limit`` requests per ``period`` seconds (fixed window)."""

    limit: int
    period: int

    def __str__(self) -> str:
        return f"{self.limit}/{self.period}s"


def parse_rate(value: str | None) -> RateSpec | None:
    """Parse ``"120/minute"`` / ``"5/10s"`` / ``"1000/hour"``.

    Returns ``None`` for a disabled limit (blank, ``off``, ``none``, ``0``).
    Raises :class:`RateLimitError` for anything else that does not parse, so a
    typo fails loudly at boot instead of silently disabling protection.
    """
    if value is None or value.strip().lower() in _OFF_WORDS:
        return None
    match = _RATE_RE.match(value)
    if match is None:
        raise RateLimitError(f"invalid rate {value!r}; expected '<count>/<second|minute|hour|day>'")
    count, multiple, unit = int(match.group(1)), match.group(2), match.group(3).lower()
    seconds = _PERIODS.get(unit)
    if seconds is None:
        raise RateLimitError(f"invalid rate {value!r}: unknown period {unit!r}")
    if count <= 0:
        return None
    return RateSpec(limit=count, period=seconds * (int(multiple) if multiple else 1))


@dataclass(frozen=True, slots=True)
class WindowResult:
    allowed: bool
    #: Seconds until the current window ends (the ``Retry-After`` value).
    retry_after: int
    count: int


class WindowStore(Protocol):
    async def hit(self, key: str, spec: RateSpec, *, sliding: bool = False) -> WindowResult:
        """Count one request against *key* and report whether it is within budget.

        ``sliding`` restarts the window on every hit, so the count only resets
        after a full ``spec.period`` with no hits — the shape of the users
        account-lockout counter, which this must match hit for hit.
        """
        ...

    async def peek(self, key: str, spec: RateSpec) -> WindowResult:
        """Report *key*'s current window without counting.

        ``allowed`` answers "would one more hit be within budget", so a caller
        can refuse before doing any work and count only what failed — the
        login lockout counts wrong passwords, not attempts.
        """
        ...

    async def reset(self, key: str) -> None:
        """Forget *key*'s window, as if it had never been hit."""
        ...


class InProcessWindowStore:
    """Per-process fixed-window counters. Not shared between workers."""

    _MAX_KEYS = 50_000

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._windows: dict[str, tuple[int, int]] = {}  # key -> (window_end_ms, count)

    def _live_entry(self, key: str, now: float) -> tuple[int, int] | None:
        """*key*'s ``(window_end_ms, count)``, or ``None`` if absent or expired."""
        entry = self._windows.get(key)
        if entry is None or entry[0] <= now * 1000:
            return None
        return entry

    @staticmethod
    def _retry_s(end_ms: int, now: float) -> int:
        return max(1, math.ceil(end_ms / 1000 - now))

    async def hit(self, key: str, spec: RateSpec, *, sliding: bool = False) -> WindowResult:
        now = self._clock()
        entry = self._live_entry(key, now)
        if entry is None:
            if len(self._windows) >= self._MAX_KEYS:
                self._sweep(now)
            entry = (int(now * 1000) + spec.period * 1000, 0)
        end_ms, count = entry
        if sliding:
            end_ms = int(now * 1000) + spec.period * 1000
        count += 1
        self._windows[key] = (end_ms, count)
        retry = self._retry_s(end_ms, now)
        return WindowResult(allowed=count <= spec.limit, retry_after=retry, count=count)

    async def peek(self, key: str, spec: RateSpec) -> WindowResult:
        now = self._clock()
        entry = self._live_entry(key, now)
        if entry is None:
            return WindowResult(allowed=spec.limit > 0, retry_after=0, count=0)
        end_ms, count = entry
        retry = self._retry_s(end_ms, now)
        return WindowResult(allowed=count < spec.limit, retry_after=retry, count=count)

    async def reset(self, key: str) -> None:
        self._windows.pop(key, None)

    def _sweep(self, now: float) -> None:
        now_ms = now * 1000
        self._windows = {k: v for k, v in self._windows.items() if v[0] > now_ms}
        if len(self._windows) >= self._MAX_KEYS:
            # Everything is live: shed the oldest half rather than grow unbounded.
            keep = sorted(self._windows.items(), key=lambda kv: kv[1][0], reverse=True)
            self._windows = dict(keep[: self._MAX_KEYS // 2])


RateKey = Literal["user", "ip", "user_or_ip", "tenant"]


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    """A per-route limit: ``rate`` per ``key``, optionally for some methods only."""

    rate: str
    key: RateKey = "user_or_ip"
    methods: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if parse_rate(self.rate) is None:
            raise RateLimitError("A RateLimitRule needs a real rate, not a disabled one")
        if self.methods is not None:
            object.__setattr__(self, "methods", frozenset(m.upper() for m in self.methods))


class RateLimitRegistry:
    """Per-route rules from ``register_rate_limits``; most specific match wins.

    Exact beats regex beats the longest prefix; a tie keeps the first
    registration and logs a warning. ``enabled`` is evaluated per request.
    """

    def __init__(self) -> None:
        self._rules: PathRuleSet[RateLimitRule] = PathRuleSet("rate-limit rule")

    def add_exact(
        self, path: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        self._rules.add(KIND_EXACT, path, rule, methods=rule.methods, enabled=enabled)

    def add_prefix(
        self, prefix: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        self._rules.add(KIND_PREFIX, prefix, rule, methods=rule.methods, enabled=enabled)

    def add_regex(
        self, pattern: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        self._rules.add(KIND_REGEX, pattern, rule, methods=rule.methods, enabled=enabled)

    def replace_exact(
        self, path: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        """Override this path for rule.methods (all methods when omitted)."""
        self._rules.replace(KIND_EXACT, path, rule, methods=rule.methods, enabled=enabled)

    def replace_prefix(
        self, prefix: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        """Override this prefix for rule.methods; preserve other methods."""
        self._rules.replace(KIND_PREFIX, prefix, rule, methods=rule.methods, enabled=enabled)

    def replace_regex(
        self, pattern: str, rule: RateLimitRule, *, enabled: Callable[[], bool] | None = None
    ) -> None:
        """Override this literal regex for rule.methods; preserve other methods."""
        self._rules.replace(KIND_REGEX, pattern, rule, methods=rule.methods, enabled=enabled)

    def match(self, method: str, path: str) -> RateLimitRule | None:
        return self._rules.match(method, path)

    def match_entry(self, method: str, path: str) -> tuple[str, str, RateLimitRule] | None:
        """``(kind, pattern, rule)`` of the match, so a bucket can be named after it."""
        return self._rules.match_entry(method, path)

    def __len__(self) -> int:
        return len(self._rules)
