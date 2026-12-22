"""One-line CLI reports for module-graph errors that otherwise print a traceback."""

from __future__ import annotations

from typing import Any


def circular_dependency_message(exc: Any) -> str:
    """Name each edge of the cycle and which declaration (``depends_on`` or optional) made it."""
    edges = getattr(exc, "edges", None) or []
    if edges:
        hops = ", ".join(f"{a} -> {b} ({kind})" for a, b, kind in edges)
    else:
        hops = " -> ".join(getattr(exc, "cycle", []) or [str(exc)])
    return (
        f"modules depend on each other in a circle: {hops}. "
        "`depends_on` and `optional_depends_on` both order loading, so each edge counts. "
        "Remove one: declare the dependency in one direction only, and let the other "
        "module import what it needs (an event class, a contract) from that module."
    )
