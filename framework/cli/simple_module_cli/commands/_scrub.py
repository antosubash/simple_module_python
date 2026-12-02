"""Stdlib-only credential and URL scrubbing for CLI output.

Kept dependency-free so ``simple_module_cli`` preserves its minimal standalone
runtime dependency set.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from urllib.parse import unquote

REDACTED = "[Filtered]"
TRUNCATED = "...[truncated]"
MAX_TEXT = 64 * 1024
_MAX_SCRUB_INPUT = MAX_TEXT * 4

# Substring words: any key containing one is sensitive, case-insensitively.
_SUBSTRING_WORDS = (
    r"passw(?:or)?d|passphrase|pwd|secret|token|authori[sz]ation|cookie|session"
    r"|api[-_]?key|csrf|xsrf|credential|private[-_]?key|signature|dsn|jwt|bearer"
    r"|database[-_]?url|redis[-_]?url"
)
_BOUNDED_WORDS = ("auth", "pass", "otp", "pin", "sid", "sig")


def _bounded(word: str) -> str:
    title, upper = word.capitalize(), word.upper()
    return (
        rf"(?-i:(?:(?<![A-Za-z0-9])(?:{word}|{title})|(?<=[a-z0-9]){title})(?![a-z])"
        rf"|(?<![A-Za-z0-9]){upper}(?![A-Za-z]))"
    )


_SENSITIVE_WORDS = "|".join((_SUBSTRING_WORDS, *map(_bounded, _BOUNDED_WORDS)))
_SENSITIVE_KEY_RE = re.compile(rf"(?:{_SENSITIVE_WORDS})", re.IGNORECASE)
_QUERY_PARAM = re.compile(r"(?P<prefix>[?&])(?P<key>[^=&#\s]+)=(?P<value>[^&#\s]*)")
_HEADER_LINE = re.compile(
    r"(?<![\w\-])(?P<key>(?:proxy-)?authori[sz]ation|(?:set-)?cookie)[ \t]*:[^\r\n]*",
    re.IGNORECASE,
)
_KEY_VALUE = re.compile(
    rf"""(?P<key>(?<![\w.\-])\\?["']?[\w.\-]{{0,64}}(?:{_SENSITIVE_WORDS})[\w.\-]{{0,64}}"""
    r"""\\?["']?[ \t]{0,8}[=:][ \t]{0,8})"""
    rf"""(?!{re.escape(REDACTED)})"""
    r"""(?:(?P<quote>\\?["'])(?:(?!(?P=quote))(?:\\.|[^\r\n\\]))*(?P<end_quote>(?P=quote))?"""
    r"""|(?:(?:Bearer|Basic|Token|Digest)[ \t]+)?[^\s&,;"'}\]\\]+)""",
    re.IGNORECASE,
)
_SCHEME_CREDENTIAL = re.compile(
    r"\b(Bearer|Basic|Token|Digest)[ \t]+[A-Za-z0-9._~+/=\-]+", re.IGNORECASE
)
# Known DB/cache DSNs whose passwords may hold raw `/`, `?`, `#`, `://`, or spaces before `@host`.
_DSN_SCHEMES = (
    r"postgresql|postgres|mysql|mariadb|mssql|oracle|redis|rediss"
    r"|amqp|amqps|mongodb|clickhouse|cockroachdb"
)
_DSN_START = re.compile(rf"\b(?:{_DSN_SCHEMES})(?:\+[a-z0-9_.\-]+)?://", re.IGNORECASE)
_ANY_URL_SEP = re.compile(r"(?<!\s)\s+[a-z][a-z0-9+.\-]{0,30}://", re.IGNORECASE)
_HOST_PORT_ONLY = re.compile(
    r"(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._\-]+):\d+(?:/[^\s?#]*)?"
    r"(?:\?[A-Za-z0-9_.\-%]+=[^\s]*)?(?:\s|$)"
)
_DSN_HOST_START = re.compile(r"[A-Za-z0-9._\-\[:/]")
_AUTHORITY_END = re.compile(
    r"(?:(?:\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9._\-]+)(?::\d+)?(?:/[^\s?#@]*)?|/[^\s?#@]*)"
    r"(?:#[^\s?@]*)?(?=$|\s|\?[A-Za-z0-9_.\-%]+=)"
)
_UNCLOSED_DSN = re.compile(
    rf"(?P<scheme>\b(?:{_DSN_SCHEMES})(?:\+[a-z0-9_.\-]+)?://)"
    r"[^:/@?#\r\n\s]*:[^\r\n@]*$",
    re.IGNORECASE,
)
# Generic URL userinfo: scheme://user:pass@ or scheme://user@.
_URL_USERINFO = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.\-]{0,30}://)"
    r"(?:[^\s:/@?#]*:[^\s/]*|[^\s/?#@]+)@",
    re.IGNORECASE,
)
_JWT = re.compile(r"(?<![\w\-])eyJ[\w\-]{6,}\.[\w\-]{6,}\.[\w\-]*")
_LONG_TOKEN = re.compile(r"(?<![\w\-])[\w\-]{32,}={0,2}(?![\w\-=])")
_HAS_DIGIT = re.compile(r"\d")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:[_\-][a-z0-9]+)+")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _redact_query_param(match: re.Match[str]) -> str:
    raw_key = match["key"]
    decoded = unquote(raw_key)
    if decoded.lower() == "code" or _SENSITIVE_KEY_RE.search(decoded):
        return f"{match['prefix']}{raw_key}={REDACTED}"
    return match[0]


def _redact_key_value(match: re.Match[str]) -> str:
    return f"{match['key']}{match['quote'] or ''}{REDACTED}{match['end_quote'] or ''}"


def _redact_long_token(match: re.Match[str]) -> str:
    token = match[0]
    if not (_HAS_DIGIT.search(token) and _HAS_LETTER.search(token)):
        return token
    if _IDENTIFIER.fullmatch(token) or _UUID.fullmatch(token):
        return token
    return REDACTED


def _scrub_dsn_userinfo(text: str) -> str:
    """Redact user:pass@ in DB/cache DSNs in linear time without eating neighboring URLs."""
    all_ats = [
        pos
        for pos in range(len(text) - 1)
        if text[pos] == "@" and _DSN_HOST_START.match(text, pos + 1, pos + 2)
    ]
    if not all_ats:
        return text
    out: list[str] = []
    cursor = 0
    for match in _DSN_START.finditer(text):
        start = match.end()
        if start < cursor:
            continue
        eol = text.find("\n", start)
        line_end = len(text) if eol == -1 else eol
        seg_end = line_end
        next_url = _ANY_URL_SEP.search(text, start, line_end)
        if next_url is not None:
            url_pos = next_url.start()
            at_idx = bisect_left(all_ats, start)
            has_at = at_idx < len(all_ats) and all_ats[at_idx] < url_pos
            if (
                has_at
                or text.find(":", start, url_pos) == -1
                or _HOST_PORT_ONLY.match(text, start, url_pos) is not None
            ):
                seg_end = url_pos
        colon = text.find(":", start, seg_end)
        if colon == -1 or any(ch in text[start:colon] for ch in "/@?# \t\r"):
            continue
        lo = bisect_left(all_ats, colon + 1)
        hi = bisect_left(all_ats, seg_end)
        if lo >= hi:
            continue
        chosen = all_ats[lo]
        for idx in range(lo + 1, hi):
            nxt = all_ats[idx]
            auth = _AUTHORITY_END.match(text, chosen + 1, seg_end)
            if auth is not None and auth.end() <= nxt:
                if auth.end() < seg_end and text[auth.end()] == "?":
                    break
                cand = text[chosen + 1 : auth.end()]
                nxt_auth = _AUTHORITY_END.match(text, nxt + 1, seg_end)
                nxt_cand = text[nxt + 1 : nxt_auth.end()] if nxt_auth is not None else ""
                nxt_looks_dsn = bool(nxt_cand) and (
                    "/" in nxt_cand or ":" in nxt_cand or "." not in nxt_cand
                )
                if not (not any(c in cand for c in ".:/#") and nxt_looks_dsn):
                    break
            chosen = nxt
        out.extend((text[cursor:start], REDACTED))
        cursor = chosen
    if not out:
        return text
    out.append(text[cursor:])
    return "".join(out)


def _scrub_patterns(text: str) -> str:
    text = _scrub_dsn_userinfo(text)
    text = _URL_USERINFO.sub(rf"\g<scheme>{REDACTED}@", text)
    text = _HEADER_LINE.sub(rf"\g<key>: {REDACTED}", text)
    text = _QUERY_PARAM.sub(_redact_query_param, text)
    text = _KEY_VALUE.sub(_redact_key_value, text)
    text = _SCHEME_CREDENTIAL.sub(rf"\1 {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    return _LONG_TOKEN.sub(_redact_long_token, text)


def _trim_incomplete_tail(text: str) -> str:
    """Drop an incomplete trailing token/URL or unclosed DSN when pre-slicing oversized inputs."""
    text = _UNCLOSED_DSN.sub(rf"\g<scheme>{REDACTED}", text)
    if not text or text[-1].isspace():
        return text
    idx = len(text) - 1
    while idx >= 0 and not text[idx].isspace():
        idx -= 1
    return text[: idx + 1]


def scrub_text(text: str) -> str:
    """Redact URL userinfo and secret-looking values from CLI output strings."""
    oversized = len(text) > _MAX_SCRUB_INPUT
    if oversized:
        text = _trim_incomplete_tail(text[:_MAX_SCRUB_INPUT])
    scrubbed = _scrub_patterns(text)
    if oversized or len(scrubbed) > MAX_TEXT:
        return scrubbed[:MAX_TEXT] + TRUNCATED
    return scrubbed
