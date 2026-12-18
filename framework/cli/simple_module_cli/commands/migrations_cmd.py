"""Create schema revisions and prepare frozen upgrades in the host's Alembic graph."""

from __future__ import annotations

import ast
import os
import re
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import typer

from simple_module_cli.commands._json_output import emit_json, redirect_stdout_to_stderr
from simple_module_cli.migrations._migration_support import (
    NO_ALEMBIC_CONFIG,
    data_upgrade_entry_points,
    resolve_alembic_ini,
    resolve_project_root,
)
from simple_module_cli.migrations._status import (
    collect_migration_status,
    format_migration_status_human,
)
from simple_module_cli.scaffold.case import to_snake_case
from simple_module_cli.sources._add_install import _default_exec_runner

migrations_app = typer.Typer(help="Create and prepare host-owned Alembic revisions.")


@contextmanager
def _scoped_env(key: str, value: str) -> Generator[None]:
    previous = os.environ.get(key)
    os.environ[key] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous


def _target_module_env_var() -> str:
    try:
        from simple_module_core.modules.discovery import SM_MIGRATION_TARGET_MODULE_ENV
    except ImportError:
        return "SM_MIGRATION_TARGET_MODULE"
    return SM_MIGRATION_TARGET_MODULE_ENV


def _module_depends_on_labels(label: str, existing_labels: set[str]) -> list[str]:
    """Return sorted existing branch labels that ``label``'s module depends on."""
    try:
        from simple_module_core.modules.discovery import (
            discover_modules,
            get_module_package_name,
            module_package_labels,
            resolve_target_module,
        )
        from simple_module_core.modules.discovery import (
            to_snake_case as core_to_snake_case,
        )
    except ImportError:
        return []
    try:
        modules = discover_modules(strict=True)
        mod = resolve_target_module(label, modules)
    except Exception as exc:
        raise typer.BadParameter(
            f"Failed to discover modules while resolving migration dependencies: {exc}"
        ) from exc

    if mod is None:
        return []

    by_name = {candidate.meta.name: candidate for candidate in modules}
    deps: set[str] = set()
    for dep in mod.meta.depends_on:
        dep_norm = core_to_snake_case(dep)
        try:
            dep_mod = by_name.get(dep) or resolve_target_module(dep_norm, modules)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        if dep_mod is None:
            if dep_norm != label and dep_norm in existing_labels:
                deps.add(dep_norm)
            continue
        dep_pkg = get_module_package_name(dep_mod)
        dep_alias = dep_pkg.replace(".", "_")
        other_pkg_labels = {
            other_label
            for other in modules
            if other is not dep_mod
            for other_label in module_package_labels(other)[1]
        }
        if dep_alias != dep_pkg and dep_alias in other_pkg_labels and dep_alias in existing_labels:
            raise typer.BadParameter(
                f"Ambiguous migration branch label {dep_alias!r} for dependency {dep!r}: "
                f"collides with another installed module"
            )
        allowed = {dep_pkg} | (
            {dep_alias, core_to_snake_case(dep_mod.meta.name)} - other_pkg_labels
        )
        candidates = (allowed & existing_labels) - {label}
        if len(candidates) > 1:
            raise typer.BadParameter(
                f"Ambiguous migration branch labels for dependency {dep!r}: "
                f"{', '.join(sorted(candidates))}"
            )
        deps.update(candidates)
    return sorted(deps)


@migrations_app.command("new")
def new_revision(
    module: Annotated[str, typer.Argument(help="Module branch label (e.g. orders).")],
    message: Annotated[str, typer.Option("--message", "-m", help="Revision description.")],
    config: Annotated[Path | None, typer.Option("--config", help="Host alembic.ini.")] = None,
) -> None:
    """Autogenerate on a module's head, or start its first labelled root."""
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from alembic.util.exc import CommandError
    except ImportError as exc:
        raise typer.BadParameter("Run this command in a host with Alembic installed") from exc

    label = to_snake_case(module)
    if not re.fullmatch(r"[a-z][a-z0-9_]*", label):
        raise typer.BadParameter("Module label must be a Python-style module name")
    ini = resolve_alembic_ini(override=config)
    if ini is None:
        raise typer.BadParameter(NO_ALEMBIC_CONFIG)
    ini = ini.resolve()
    try:
        script = ScriptDirectory.from_config(Config(str(ini)))
        labels = {name for rev in script.walk_revisions() for name in rev.branch_labels}
        if label in labels:
            script.get_revision(f"{label}@head")  # refuse ambiguous module heads
    except CommandError as exc:
        raise typer.BadParameter(str(exc)) from exc
    root = resolve_project_root().resolve()
    cmd = ["uv", "run"]
    if ini.parent == root / "host":
        cmd.extend(["--project", str(ini.parent)])
    cmd.extend(["alembic", "-c", str(ini), "revision", "--autogenerate", "-m", message])
    if label in labels:
        cmd.extend(["--head", f"{label}@head"])
    else:
        cmd.extend(
            [
                "--head",
                "base",
                "--branch-label",
                label,
                "--version-path",
                str(script._version_locations[0]),
            ]
        )
        for dep_label in _module_depends_on_labels(label, labels):
            cmd.extend(["--depends-on", f"{dep_label}@head"])
    with _scoped_env(_target_module_env_var(), label):
        raise typer.Exit(_default_exec_runner(cmd, root))


@migrations_app.command("prepare")
def prepare(
    upgrade_id: Annotated[str, typer.Argument(help="Stable framework upgrade id.")],
    head: Annotated[str, typer.Option("--head", help="Explicit host head or label@head.")],
    config: Annotated[Path | None, typer.Option("--config", help="Host alembic.ini.")] = None,
) -> None:
    """Write a self-contained revision; never connect to or migrate the database."""
    entries = data_upgrade_entry_points()
    recipes = entries.select(name=upgrade_id)
    if not recipes:
        available = ", ".join(sorted(entries.names)) or "none"
        raise typer.BadParameter(f"Unknown upgrade {upgrade_id!r}. Available upgrades: {available}")
    if len(recipes) > 1:
        providers = ", ".join(
            f"{entry.dist.name} ({entry.value})" if entry.dist else entry.value for entry in recipes
        )
        raise typer.BadParameter(
            f"Multiple installed recipes for upgrade {upgrade_id!r}: {providers}"
        )
    try:
        from alembic.config import Config
        from alembic.script import Script, ScriptDirectory
        from alembic.util.exc import CommandError
    except ImportError as exc:
        raise typer.BadParameter(
            "Run this command in the host environment with Alembic installed"
        ) from exc

    ini = resolve_alembic_ini(override=config)
    if ini is None:
        raise typer.BadParameter(
            f"Alembic config not found: {config}" if config else NO_ALEMBIC_CONFIG
        )
    try:
        script = ScriptDirectory.from_config(Config(str(ini)))
        parent = script.get_revision(head)
        if parent is None or not parent.is_head:
            raise typer.BadParameter("--head must resolve to one existing host head")
        existing = {name for rev in script.walk_revisions() for name in rev.branch_labels}
    except CommandError as exc:
        raise typer.BadParameter(str(exc)) from exc

    parent_path = Path(parent.path)
    # Alembic resolves file symlinks before exposing parent.path.
    if parent_path.suffix != ".py" or not any(
        Path(candidate).resolve() == parent_path and not Path(candidate).is_symlink()
        for location in script._version_locations
        for candidate in Script._list_py_dir(script, Path(location))
    ):
        raise typer.BadParameter("--head must be a source revision in a scanned version directory")

    # Frozen source is copied, so future package changes cannot change this revision.
    try:
        recipe = next(iter(recipes)).load()()
        if not isinstance(recipe, tuple) or len(recipe) != 2:
            raise ValueError("expected a (branch label, Python source) tuple")
        label, source = recipe
        if not isinstance(label, str) or not label.strip() or not isinstance(source, str):
            raise ValueError("expected a nonempty branch label and Python source")
    except Exception as exc:
        raise typer.BadParameter(f"Could not load recipe for {upgrade_id!r}: {exc}") from exc
    revision = uuid4().hex[:12]
    branch_labels = None if label in existing else (label,)
    identifiers = (
        f"\nrevision = {revision!r}\ndown_revision = {parent.revision!r}\n"
        f"branch_labels = {branch_labels!r}\ndepends_on = None\n"
    )
    slug = re.sub(r"[^\w-]", "_", upgrade_id)
    path = parent_path.with_name(f"{revision}_{slug}.py")
    source += identifiers
    try:
        tree = ast.parse(source.encode("utf-8"), filename=str(path))
        compile(tree, str(path), "exec")
    except (SyntaxError, ValueError) as exc:
        raise typer.BadParameter(f"Invalid revision from recipe {upgrade_id!r}: {exc}") from exc
    functions = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            args = node.args
            if len(args.defaults) == len(args.posonlyargs) + len(args.args) and all(
                default is not None for default in args.kw_defaults
            ):
                functions.add(node.name)
    if not {"upgrade", "downgrade"} <= functions:
        raise typer.BadParameter(
            f"Recipe {upgrade_id!r} needs upgrade() and downgrade() with no required arguments"
        )
    with path.open("x", encoding="utf-8") as output:
        output.write(source)
    typer.echo(f"Prepared {upgrade_id}: {path}. Review it, then run alembic upgrade heads.")


@migrations_app.command("status")
def status_command(
    config: Annotated[Path | None, typer.Option("--config", help="Host alembic.ini.")] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON to stdout."),
    ] = False,
) -> None:
    """Show Alembic branch heads and whether the database is up to date."""
    if json_output:
        with redirect_stdout_to_stderr():
            code, payload = collect_migration_status(config=config)
        emit_json(payload)
        raise typer.Exit(code)

    code, payload = collect_migration_status(config=config)
    if code != 0:
        typer.echo(f"ERROR: {payload['error']}", err=True)
        raise typer.Exit(code)
    typer.echo(format_migration_status_human(payload))
    raise typer.Exit(code)
