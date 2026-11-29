"""Dotted path assignment and array-index traversal for ``--set`` / ``--set-json``."""

from __future__ import annotations

from collections.abc import Callable

from simple_module_remote.schema.loader import resolve_ref, unwrap_nullable

__all__ = ["MAX_ARRAY_INDEX", "assign_path", "existing_list"]

MAX_ARRAY_INDEX = 1000
_MAX_INDEX_DIGITS = len(str(MAX_ARRAY_INDEX))


def _is_int_segment(part: str) -> bool:
    if part.isascii() and part.isdigit():
        return True
    return part.startswith("-") and len(part) > 1 and part[1:].isascii() and part[1:].isdigit()


def _parse_index(part: str, key: str, flag: str, error: type[Exception]) -> int:
    if part.startswith("-"):
        raise error(f"{flag} {key}: negative array index {part!r} is not allowed")
    digits = part.lstrip("0") or "0"
    if len(digits) > _MAX_INDEX_DIGITS or int(digits) > MAX_ARRAY_INDEX:
        raise error(f"{flag} {key}: array index exceeds maximum ({MAX_ARRAY_INDEX})")
    return int(digits)


def existing_list(body: dict, key: str) -> list | None:
    """The list currently at ``key`` (dotted), or ``None`` when it is not a list."""
    node: object = body
    for part in key.split("."):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isascii() and part.isdigit():
            digits = part.lstrip("0") or "0"
            if len(digits) > _MAX_INDEX_DIGITS:
                return None
            idx = int(digits)
            node = node[idx] if idx < len(node) else None
        else:
            return None
    return node if isinstance(node, list) else None


def _step_schema(
    root: dict,
    schema: dict | None,
    part: str,
    *,
    as_index: bool,
    type_of: Callable[[dict | None, dict], str | None],
    object_shape: Callable[[dict, dict], tuple[dict, list[str]]],
) -> dict | None:
    if schema is None:
        return None
    resolved = unwrap_nullable(root, resolve_ref(root, schema))
    if as_index and type_of(resolved, root) == "array":
        items = resolved.get("items")
        return resolve_ref(root, items) if isinstance(items, dict) else None
    nxt = object_shape(root, resolved)[0].get(part)
    return resolve_ref(root, nxt) if isinstance(nxt, dict) else None


def _want_list(
    child: object,
    child_schema: dict | None,
    next_part: str,
    root: dict,
    type_of: Callable[[dict | None, dict], str | None],
) -> bool:
    if isinstance(child, list):
        return True
    if isinstance(child, dict):
        return False
    kind = type_of(child_schema, root)
    if kind == "object":
        return False
    if kind == "array":
        return True
    return _is_int_segment(next_part)


def assign_path(
    target: dict,
    key: str,
    value: object,
    flag: str,
    *,
    error: type[Exception],
    body_schema: dict | None,
    root: dict,
    type_of: Callable[[dict | None, dict], str | None],
    object_shape: Callable[[dict, dict], tuple[dict, list[str]]],
) -> None:
    """Assign ``value`` at dotted ``key`` inside ``target``, creating dicts or lists."""
    parts = key.split(".")
    if not all(parts):
        raise error(f"{flag} {key}: empty path segment")
    if _is_int_segment(parts[0]) and type_of(body_schema, root) != "object":
        raise error(f"{flag} {key}: cannot use array index {parts[0]!r} on an object")
    node: dict | list = target
    cur_schema = body_schema
    for i, part in enumerate(parts[:-1]):
        next_part = parts[i + 1]
        if isinstance(node, list):
            if not _is_int_segment(part):
                raise error(f"{flag} {key}: {parts[i - 1]!r} is not an object")
            idx = _parse_index(part, key, flag, error)
            if len(node) <= idx:
                node.extend([None] * (idx + 1 - len(node)))
            child_schema = _step_schema(
                root, cur_schema, part, as_index=True, type_of=type_of, object_shape=object_shape
            )
            want_list = _want_list(node[idx], child_schema, next_part, root, type_of)
            if node[idx] is None:
                node[idx] = [] if want_list else {}
            child = node[idx]
        else:
            child_schema = _step_schema(
                root, cur_schema, part, as_index=False, type_of=type_of, object_shape=object_shape
            )
            want_list = _want_list(node.get(part), child_schema, next_part, root, type_of)
            if part not in node or node[part] is None:
                node[part] = [] if want_list else {}
            child = node[part]
        if want_list and not isinstance(child, list):
            raise error(f"{flag} {key}: {part!r} is not an array")
        if not want_list and not isinstance(child, dict):
            raise error(f"{flag} {key}: {part!r} is not an object")
        node, cur_schema = child, child_schema
    last = parts[-1]
    if isinstance(node, list):
        if not _is_int_segment(last):
            raise error(f"{flag} {key}: {parts[-2]!r} is not an object")
        idx = _parse_index(last, key, flag, error)
        if len(node) <= idx:
            node.extend([None] * (idx + 1 - len(node)))
        node[idx] = value
    else:
        node[last] = value
