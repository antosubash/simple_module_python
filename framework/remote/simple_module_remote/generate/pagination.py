"""Fetch every page of a list endpoint, whatever shape it paginates in."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any, Literal

from simple_module_remote.generate.operations import Operation

__all__ = [
    "PaginationStyle",
    "first_page_params",
    "iter_items",
    "pagination_style",
    "paging_conflict",
]

PaginationStyle = Literal[
    "page_envelope",
    "page_per_page",
    "file_storage",
    "page_size_envelope",
    "page_size_array",
    "limit_offset",
    "limit_offset_envelope",
]

PAGE = "page"
PER_PAGE = "per_page"
PAGE_SIZE = "page_size"
LIMIT = "limit"
OFFSET = "offset"
DEFAULT_PER_PAGE = 100
_ARRAY_STYLES = frozenset({"page_per_page", "page_size_array", "limit_offset"})
_OFFSET_STYLES = frozenset({"limit_offset", "limit_offset_envelope"})


def pagination_style(op: Operation, response_schema: dict | None) -> PaginationStyle | None:
    """Which paging shape ``op`` uses, or ``None`` when it does not paginate."""
    names = {p.name for p in op.params if p.location == "query"}
    if not response_schema:
        return None
    is_array = response_schema.get("type") == "array"
    props = response_schema.get("properties") or {}
    has_items = "items" in props
    if {PAGE, PER_PAGE} <= names:
        if is_array:
            return "page_per_page"
        if has_items:
            return "page_envelope" if "pages" in props else "file_storage"
    if {PAGE, PAGE_SIZE} <= names:
        if is_array:
            return "page_size_array"
        if has_items:
            return "page_size_envelope"
    if {LIMIT, OFFSET} <= names:
        if is_array:
            return "limit_offset"
        if has_items:
            return "limit_offset_envelope"
    return None


def _size_key(style: PaginationStyle) -> str:
    if style in _OFFSET_STYLES:
        return LIMIT
    if style in ("page_size_envelope", "page_size_array"):
        return PAGE_SIZE
    return PER_PAGE


def paging_conflict(style: PaginationStyle, params: dict) -> str | None:
    """Error message when caller params conflict with ``--all``/``--limit``, else ``None``."""
    if style in _OFFSET_STYLES:
        if OFFSET in params:
            return "--all and --limit start at offset 0: drop --offset"
        return None
    if PAGE in params:
        return "--all and --limit start at page 1: drop --page"
    return None


def first_page_params(style: PaginationStyle, params: dict) -> dict:
    """Query parameters for the first page request of ``style``."""
    query = dict(params)
    query.setdefault(_size_key(style), DEFAULT_PER_PAGE)
    if style in _OFFSET_STYLES:
        query[OFFSET] = int(query.get(OFFSET) or 0)
    else:
        query[PAGE] = int(query.get(PAGE) or 1)
    return query


def _items_of(payload: Any, style: PaginationStyle) -> tuple[list[Any], dict]:
    if style in _ARRAY_STYLES:
        return (payload if isinstance(payload, list) else []), {}
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return payload["items"], payload
    return [], {}


def _exhausted(
    meta: dict, style: PaginationStyle, cursor: int, requested: int, count: int
) -> bool | None:
    """Whether this was the last page according to the response metadata; ``None`` if unknown."""
    if style in ("page_envelope", "page_size_envelope") and isinstance(meta.get("pages"), int):
        return cursor >= meta["pages"]
    if style in ("file_storage", "page_size_envelope") and isinstance(meta.get("total"), int):
        key = _size_key(style)
        served = meta.get(key) if isinstance(meta.get(key), int) else requested
        return (cursor - 1) * served + count >= meta["total"]
    if style == "limit_offset_envelope" and isinstance(meta.get("total"), int):
        return cursor + count >= meta["total"]
    return None


def iter_items(
    fetch: Callable[[dict], Any],
    style: PaginationStyle,
    params: dict,
    limit: int | None,
    on_progress: Callable[[int], None],
) -> Iterator[Any]:
    """Yield items page by page; stop on a short or empty page, the last page, or ``limit``."""
    query = first_page_params(style, params)
    size_key = _size_key(style)
    page_size = int(query[size_key])
    is_offset = style in _OFFSET_STYLES
    cursor = int(query[OFFSET] if is_offset else query[PAGE])
    seen = 0
    while limit is None or seen < limit:
        query[OFFSET if is_offset else PAGE] = cursor
        items, meta = _items_of(fetch(dict(query)), style)
        for item in items:
            if limit is not None and seen >= limit:
                return
            seen += 1
            yield item
        on_progress(seen)
        if not items:
            return
        done = _exhausted(meta, style, cursor, page_size, len(items))
        # The server may clamp page size, so a short page only ends the walk without metadata.
        if done or (done is None and len(items) < page_size):
            return
        cursor += len(items) if is_offset else 1
