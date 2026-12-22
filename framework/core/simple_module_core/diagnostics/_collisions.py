"""SM041: two modules claiming the same route, view or admin view prefix, or permission key.

A warning, not an error: a module may extend another under its prefix on purpose.
Nothing else notices when it is a mistake: one module's routes hide the other's
(``/tickets/`` renders the wrong page), and a permission key owned by two modules
cannot be told apart in the role editor. Both are plain equality checks over what
modules declare. The prefix half is static (doctor and dev boot). The permission half
reads the registry at a dev boot and re-runs each module's ``register_permissions``
in doctor, which costs more than a boot should pay.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel
from simple_module_core.modules._module_conventions import to_snake_case

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

logger = logging.getLogger(__name__)

COLLISION_CODE = "SM041"
# ModuleMeta copies AdminSurface.prefix into admin_view_prefix and refuses a mismatch.
_SET_BY = {"admin_view_prefix": "admin prefix (AdminSurface.prefix, or admin_view_prefix)"}


def _warning(message: str, suggestion: str) -> Diagnostic:
    return Diagnostic(
        level=DiagnosticLevel.WARNING,
        code=COLLISION_CODE,
        message=message,
        module_name="Modules",
        suggestion=suggestion,
    )


def _names(owners: Sequence[str]) -> str:
    return " and ".join(repr(name) for name in owners)


def check_prefix_collisions(modules: list[ModuleBase]) -> list[Diagnostic]:
    """SM041 for each route, view and admin view prefix two modules share."""
    found: list[Diagnostic] = []
    for field in ("route_prefix", "view_prefix", "admin_view_prefix"):
        owners: dict[str, list[str]] = defaultdict(list)
        for mod in modules:
            prefix = (getattr(mod.meta, field) or "").rstrip("/")
            if prefix:
                owners[prefix].append(mod.meta.name)
        for prefix, names in owners.items():
            if len(names) > 1:
                found.append(
                    _warning(
                        f"Modules {_names(names)} both set {field}={prefix!r}; where "
                        "their paths overlap, one hides the other",
                        f"Give one of them a different {_SET_BY.get(field, field)} in its "
                        "ModuleMeta, or merge the two modules",
                    )
                )
    return found


def permission_key_collisions(key_owners: Mapping[str, Sequence[str]]) -> list[Diagnostic]:
    """SM041 for each permission key registered by more than one module."""
    return [
        _warning(
            f"Modules {_names(names)} both register permission {key!r}",
            "Keep it in one module's register_permissions and rename it in the other (permission "
            f"keys start with the module name, e.g. '{to_snake_case(names[-1])}.<action>')",
        )
        for key, names in sorted(key_owners.items())
        if len(names) > 1
    ]


def check_permission_collisions(modules: list[ModuleBase]) -> list[Diagnostic]:
    """Doctor's form of the permission half: run each ``register_permissions`` on its own registry.

    A dev boot reads the same facts off the real registry instead
    (``PermissionRegistry.key_owners``), which costs nothing extra.
    """
    owners: dict[str, list[str]] = defaultdict(list)
    for mod in modules:
        registry = PermissionRegistry()
        registry.set_owner(mod.meta.name)
        try:
            mod.register_permissions(registry)
        except Exception:  # a broken hook fails loudly at boot; this check just skips it
            logger.debug("Could not read %s permissions for SM041", mod.meta.name, exc_info=True)
            continue
        for key in registry.key_owners:
            owners[key].append(mod.meta.name)
    return permission_key_collisions(owners)
