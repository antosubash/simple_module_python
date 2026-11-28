"""Build a JSON request body from ``--json/--file/--set/--set-json`` input."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from simple_module_remote.generate.pairs import split_pair
from simple_module_remote.output.reasons import os_reason
from simple_module_remote.schema.loader import resolve_ref, unwrap_nullable

__all__ = ["BodyError", "build_json_body", "missing_required", "object_shape", "type_of"]

STDIN = "-"
MAX_ARRAY_INDEX = 1000
_TRUE = frozenset({"true", "1", "yes"})
_FALSE = frozenset({"false", "0", "no"})


class BodyError(Exception):
    """Invalid request-body input; the message names the offending flag or key."""


def _read_text(source: str, stdin: TextIO, flag: str) -> str:
    if source == STDIN:
        return stdin.read().removeprefix("\ufeff")
    try:
        return Path(source).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise BodyError(f"{flag}: cannot read {source}: {os_reason(exc)}") from None


def _reject_constant(name: str) -> object:
    raise ValueError(name)


def _finite_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):  # 1e999 overflows to infinity
        raise ValueError(text)
    return number


def _parse_json(text: str, flag: str) -> object:
    try:
        return json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
    except json.JSONDecodeError as exc:
        raise BodyError(f"{flag}: invalid JSON ({exc.msg} at position {exc.pos})") from None
    except ValueError as exc:  # NaN, Infinity and -Infinity are not JSON
        raise BodyError(f"{flag}: invalid JSON ({exc} is not allowed)") from None


def object_shape(root: dict, schema: dict) -> tuple[dict, list[str]]:
    """Properties and required names of an object schema, through a nullable wrapper
    and one level of ``allOf`` (how FastAPI composes models). ``--set`` and the
    ``--help`` field list both read fields this way, so what help shows is what
    ``--set`` coerces."""
    outer = resolve_ref(root, schema)
    inner = unwrap_nullable(root, outer)
    parts: list = []
    for node in (outer, inner) if inner is not outer else (outer,):
        composed = node.get("allOf")
        parts += [node, *(composed if isinstance(composed, list) else [])]
    props: dict = {}
    required: dict[str, None] = {}  # ordered set: errors list fields in schema order
    for part in parts:
        if not isinstance(part, dict):
            continue
        part = resolve_ref(root, part)
        if isinstance(found := part.get("properties"), dict):
            props.update(found)
        if isinstance(names := part.get("required"), list):
            required.update(dict.fromkeys(n for n in names if isinstance(n, str)))
    return props, list(required)


def _property_schema(root: dict, schema: dict | None, parts: Sequence[str]) -> dict | None:
    current = schema
    for part in parts:
        if current is None:
            return None
        if part.isascii() and part.isdigit():
            unwrapped = unwrap_nullable(root, resolve_ref(root, current))
            if type_of(unwrapped, root) == "array":
                items = unwrapped.get("items")
                current = resolve_ref(root, items) if isinstance(items, dict) else None
                continue
        nxt = object_shape(root, current)[0].get(part)
        current = nxt if isinstance(nxt, dict) else None
    return resolve_ref(root, current) if current is not None else None


def type_of(schema: dict | None, root: dict) -> str | None:
    if not schema:
        return None
    schema = unwrap_nullable(root, schema)
    declared = schema.get("type")
    if isinstance(declared, list):
        declared = next((t for t in declared if t != "null"), None)
    return declared if isinstance(declared, str) else None


def _coerce(raw: str, key: str, schema: dict | None, root: dict) -> object:
    kind = type_of(schema, root)
    try:
        if kind == "integer":
            return int(raw)
        if kind == "number":
            number = float(raw)
            if not math.isfinite(number):
                raise ValueError(raw)
            return number
    except ValueError:
        raise BodyError(f"--set {key}: expected {kind}, got {raw!r}") from None
    if kind == "array":
        # One element, coerced by the items schema; repeat --set to add more (or --set-json).
        items = unwrap_nullable(root, schema).get("items") if schema else None
        element = resolve_ref(root, items) if isinstance(items, dict) else None
        return [_coerce(raw, key, element, root)]
    if kind == "boolean":
        lowered = raw.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise BodyError(f"--set {key}: expected boolean (true/false), got {raw!r}")
    return raw


def _parse_index(part: str, key: str, flag: str) -> int | None:
    if part.isascii() and part.isdigit():
        idx = int(part)
        if idx > MAX_ARRAY_INDEX:
            raise BodyError(f"{flag} {key}: array index {idx} exceeds maximum ({MAX_ARRAY_INDEX})")
        return idx
    if part.startswith("-") and len(part) > 1 and part[1:].isascii() and part[1:].isdigit():
        raise BodyError(f"{flag} {key}: negative array index {part!r} is not allowed")
    return None


def _existing(body: dict, key: str) -> list | None:
    """The list currently at ``key`` (dotted), or ``None`` when it is not a list."""
    node: object = body
    for part in key.split("."):
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isascii() and part.isdigit():
            idx = int(part)
            node = node[idx] if idx < len(node) else None
        else:
            return None
    return node if isinstance(node, list) else None


def _related(a: str, b: str) -> bool:
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def _assign(target: dict, key: str, value: object, flag: str) -> None:
    parts = key.split(".")
    if not all(parts):
        raise BodyError(f"{flag} {key}: empty path segment")
    parsed = [_parse_index(part, key, flag) for part in parts]
    if parsed[0] is not None:
        raise BodyError(f"{flag} {key}: cannot use array index {parts[0]!r} on an object")
    node: dict | list = target
    for i in range(len(parts) - 1):
        part, idx, next_is_index = parts[i], parsed[i], parsed[i + 1] is not None
        if idx is not None:
            assert isinstance(node, list)
            if len(node) <= idx:
                node.extend([None] * (idx + 1 - len(node)))
            if node[idx] is None:
                node[idx] = [] if next_is_index else {}
            child = node[idx]
        else:
            assert isinstance(node, dict)
            if part not in node or node[part] is None:
                node[part] = [] if next_is_index else {}
            child = node[part]
        if next_is_index and not isinstance(child, list):
            raise BodyError(f"{flag} {key}: {part!r} is not an array")
        if not next_is_index and not isinstance(child, dict):
            raise BodyError(f"{flag} {key}: {part!r} is not an object")
        node = child
    last_part, last_idx = parts[-1], parsed[-1]
    if last_idx is not None:
        assert isinstance(node, list)
        if len(node) <= last_idx:
            node.extend([None] * (last_idx + 1 - len(node)))
        node[last_idx] = value
    else:
        assert isinstance(node, dict)
        node[last_part] = value


def _set_value(raw: str, key: str, stdin: TextIO, schema: dict | None, root: dict) -> object:
    if raw.startswith(r"\@"):
        return _coerce(raw[1:], key, schema, root)
    if raw.startswith("@"):
        text = _read_text(raw[1:], stdin, f"--set {key}").removesuffix("\n").removesuffix("\r")
        return _coerce(text, key, schema, root)
    if raw == "null":
        return None
    return _coerce(raw, key, schema, root)


def build_json_body(
    *,
    json_arg: str | None,
    file_arg: str | None,
    sets: Sequence[str],
    set_jsons: Sequence[str],
    body_schema: dict | None,
    root: dict,
    stdin: TextIO,
) -> dict | list | None:
    """Merge json -> file -> set-json -> set; ``None`` when no input was given."""
    stdin_users = (file_arg == STDIN) + sum(1 for s in sets if s.partition("=")[2] == f"@{STDIN}")
    if stdin_users > 1:
        raise BodyError("--file - and --set key=@- cannot both read stdin in one command")
    if json_arg is None and file_arg is None and not sets and not set_jsons:
        return None

    body: object = {}
    if json_arg is not None:
        body = _parse_json(json_arg, "--json")
    if file_arg is not None:
        loaded = _parse_json(_read_text(file_arg, stdin, "--file"), "--file")
        if isinstance(body, dict) and isinstance(loaded, dict) and json_arg is not None:
            body = {**body, **loaded}
        else:
            body = loaded
    if not isinstance(body, dict | list):
        raise BodyError("request body must be a JSON object or array")
    expected = type_of(body_schema, root)
    if expected == "object" and isinstance(body, list):
        raise BodyError("this command takes a JSON object, but --json/--file gave an array")
    if (sets or set_jsons) and not isinstance(body, dict):
        raise BodyError("--set/--set-json need an object body, but --json/--file gave an array")
    if isinstance(body, dict):
        for item in set_jsons:
            key, raw = split_pair(item, "--set-json", BodyError)
            _assign(body, key, _parse_json(raw, f"--set-json {key}"), "--set-json")
        arrays: set[str] = set()
        for item in sets:
            key, raw = split_pair(item, "--set", BodyError)
            schema = _property_schema(root, body_schema, key.split("."))
            value = _set_value(raw, key, stdin, schema, root)
            current = _existing(body, key) if key in arrays else None
            if current is not None and isinstance(value, list):
                current.extend(value)  # a repeated --set on an array field adds an element
                continue
            # Replacing a field (or an ancestor) ends any array being accumulated under it.
            arrays = {a for a in arrays if not _related(a, key)}
            _assign(body, key, value, "--set")
            if type_of(schema, root) == "array" and isinstance(value, list):
                arrays.add(key)
    return body


def missing_required(body: dict, body_schema: dict | None, root: dict) -> list[str]:
    """Top-level required property names absent from ``body``."""
    if not body_schema:
        return []
    required = object_shape(root, body_schema)[1]
    return [name for name in required if name not in body]
