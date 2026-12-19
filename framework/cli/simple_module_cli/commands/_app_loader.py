"""Shared lazy host-app loader for CLI commands (``cache``, ``schedule``, ``openapi``)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import typer


def project_root(*, set_env: bool = True) -> Path:
    root = Path(os.environ.get("SM_PROJECT_ROOT") or Path.cwd())
    if set_env:
        os.environ.setdefault("SM_PROJECT_ROOT", str(root))
    return root


def build_host_app(root: Path, *, offline: bool, command_name: str) -> Any:
    """Build the host FastAPI app lazily so ``simple_module_cli`` stays decoupled."""
    try:
        from simple_module_core.settings.dotenv import load_dotenv_into_environ
        from simple_module_hosting import create_app, merge_host_settings
        from simple_module_hosting.boot.host import _offline_settings
    except ImportError as exc:
        raise RuntimeError(
            "simple_module_hosting is not installed — run this from a host "
            f"project (`uv run smpy {command_name} ...`)."
        ) from exc

    def warn(reason: str) -> None:
        typer.echo(f"warning: {reason}", err=True)

    load_dotenv_into_environ(root / ".env")
    settings = (
        _offline_settings() if offline else merge_host_settings(strict=True, warn_unavailable=warn)
    )
    settings.in_process_scheduler = False
    return create_app(settings)


def load_host_app(app_spec: str | None, *, offline: bool, command_name: str) -> Any:
    root = project_root(set_env=not app_spec)
    if app_spec is None:
        return build_host_app(root, offline=offline, command_name=command_name)
    from simple_module_cli.commands.openapi_cmd import load_app_from_spec

    app = load_app_from_spec(app_spec, root, offline=offline)
    if hasattr(getattr(app, "state", None), "sm"):
        app.state.sm.settings.in_process_scheduler = False
    return app


__all__ = ["build_host_app", "load_host_app", "project_root"]
