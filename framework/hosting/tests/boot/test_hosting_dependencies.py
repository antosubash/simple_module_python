"""Packaging regression tests for simple_module_hosting runtime dependencies (#1466)."""

from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path

from fastapi.params import Form as FormParam
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from simple_module_hosting.i18n.i18n_routes import router as i18n_router


def _has_unconditional_requirement(specs: list[str], package_name: str) -> bool:
    expected = canonicalize_name(package_name)
    for spec in specs:
        req = Requirement(spec)
        if canonicalize_name(req.name) == expected and req.marker is None:
            return True
    return False


def test_hosting_declares_unconditional_python_multipart_dependency() -> None:
    """simple_module_hosting declares python-multipart because /i18n/set-locale uses Form."""
    route = next(r for r in i18n_router.routes if getattr(r, "path", None) == "/i18n/set-locale")
    assert any(isinstance(param.field_info, FormParam) for param in route.dependant.body_params)

    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    deps = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert _has_unconditional_requirement(deps, "python-multipart")

    requires = importlib.metadata.requires("simple_module_hosting") or []
    assert _has_unconditional_requirement(requires, "python-multipart")
