"""SM040 and SM042, read off the built app's routes and menu.

SM040: a permission key a route or menu entry asks for that no module registered.
The admin wildcard satisfies any string, so the typo "works" for admins and 403s
for everyone else; nothing else notices.

SM042: a ``POST``/``PUT``/``PATCH``/``DELETE`` under ``/api`` whose only permission
gates end in ``.view`` or ``.read``. An API token capped to that scope passes the
gate and mutates data; the gate that decides must be a write permission.
"""

from __future__ import annotations

import difflib
from collections import defaultdict
from collections.abc import Iterator
from typing import Any, NamedTuple

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from simple_module_core.access.permissions import WILDCARD, PermissionRegistry
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.web.menu import MenuRegistry

from simple_module_hosting.auth.token_guard import GATE_PERMISSION, TOKEN_GATE_ATTR

UNKNOWN_PERMISSION_CODE = "SM040"
WRITE_BEHIND_READ_CODE = "SM042"
READ_SUFFIXES = (".view", ".read")
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SHOWN = 3


class _Gated(NamedTuple):
    methods: frozenset[str]
    path: str
    gates: list[tuple[str, ...]]  # one tuple of alternatives per permission gate
    opaque: bool  # a permission gate whose keys cannot be read


def _plain(key: str) -> str:
    """The key itself: a catalogue member's repr would show its enum name."""
    return str(getattr(key, "value", key))


def _walk(dependant: Any, out: list[tuple[str, ...]], seen: set[int]) -> bool:
    """Collect permission gates under *dependant*; False when one is unreadable."""
    if id(dependant) in seen:
        return True
    seen.add(id(dependant))
    readable = True
    call = getattr(dependant, "call", None)
    if getattr(call, TOKEN_GATE_ATTR, None) == GATE_PERMISSION:
        keys = getattr(call, "permissions", None)
        if isinstance(keys, (tuple, list)) and all(isinstance(k, str) for k in keys):
            out.append(tuple(_plain(k) for k in keys))
        else:
            readable = False
    for sub in getattr(dependant, "dependencies", None) or ():
        readable = _walk(sub, out, seen) and readable
    return readable


def _gated_routes(app: FastAPI) -> Iterator[_Gated]:
    for ctx in iter_route_contexts(app.routes):
        path = getattr(ctx, "path_format", None) or ctx.path
        dependant = getattr(ctx, "dependant", None)
        if not path or dependant is None:
            continue
        gates: list[tuple[str, ...]] = []
        readable = _walk(dependant, gates, set())
        if gates or not readable:
            methods = frozenset(m.upper() for m in (ctx.methods or ()))
            yield _Gated(methods, path, gates, not readable)


def _is_registered(key: str, registry: PermissionRegistry) -> bool:
    if key == WILDCARD or key.endswith("*") or registry.has(key):
        return True
    # A runtime source owns a whole group whose keys appear after boot.
    return key.split(".", 1)[0] in registry._sources


def _unknown(key: str, where: list[str], registry: PermissionRegistry) -> Diagnostic:
    known = [_plain(k) for k in registry.all_permissions]
    close = difflib.get_close_matches(key, known, n=1, cutoff=0.7)
    shown = ", ".join(where[:_SHOWN]) + (
        f" and {len(where) - _SHOWN} more" if len(where) > _SHOWN else ""
    )
    return Diagnostic(
        level=DiagnosticLevel.WARNING,
        code=UNKNOWN_PERMISSION_CODE,
        message=(
            f"{shown} asks for permission {key!r}, which no module registered"
            + (f" (did you mean {close[0]!r}?)" if close else "")
        ),
        module_name="Permissions",
        suggestion=(
            f"Change it to {close[0]!r}, or register {key!r} in the owning module's "
            "register_permissions"
            if close
            else f"Fix the key, or register {key!r} in the owning module's register_permissions"
        ),
    )


def check_unknown_permissions(
    app: FastAPI, registry: PermissionRegistry, menu: MenuRegistry
) -> list[Diagnostic]:
    """SM040: route and menu permission keys missing from the registry."""
    where: dict[str, list[str]] = defaultdict(list)
    for route in _gated_routes(app):
        label = f"{'/'.join(sorted(route.methods - {'HEAD'})) or 'ANY'} {route.path}"
        for gate in route.gates:
            for key in gate:
                if not _is_registered(key, registry) and label not in where[key]:
                    where[key].append(label)
    for item in menu.all_items:
        for key in map(_plain, item.permissions):
            if not _is_registered(key, registry):
                where[key].append(f"Menu entry {item.label!r}")
    return [_unknown(key, labels, registry) for key, labels in sorted(where.items())]


def check_write_behind_read(app: FastAPI) -> list[Diagnostic]:
    """SM042: a mutating ``/api`` route guarded only by ``*.view``/``*.read`` gates."""
    found: list[Diagnostic] = []
    for route in _gated_routes(app):
        mutating = sorted(route.methods & WRITE_METHODS)
        if not mutating or not route.path.startswith("/api/") or route.opaque or not route.gates:
            continue
        if any(not key.endswith(READ_SUFFIXES) for gate in route.gates for key in gate):
            continue
        keys = sorted({key for gate in route.gates for key in gate})
        found.append(
            Diagnostic(
                level=DiagnosticLevel.WARNING,
                code=WRITE_BEHIND_READ_CODE,
                message=(
                    f"{'/'.join(mutating)} {route.path} is guarded only by read permission "
                    f"{', '.join(map(repr, keys))}; an API token scoped to it can change data"
                ),
                module_name="Permissions",
                suggestion=(
                    "Gate it on a write permission (e.g. '<module>.create', '<module>.update' "
                    "or '<module>.delete'), and check that permission in the service too"
                ),
            )
        )
    return found
