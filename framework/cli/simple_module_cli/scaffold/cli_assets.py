"""Project CLI package scaffolding for ``smpy new`` and ``smpy add cli``."""

from __future__ import annotations

import ast
import importlib.resources
import tomllib
from dataclasses import dataclass
from pathlib import Path

from simple_module_cli.scaffold.case import (
    InvalidScaffoldNameError,
    to_kebab_case,
    to_snake_case,
    validate_scaffold_name,
)
from simple_module_cli.sources.pyproject_edit import (
    load_pyproject,
    save_pyproject,
    write_dependency,
    write_workspace_source,
)

__all__ = [
    "RESERVED_CLI_NAMES",
    "CliScaffoldResult",
    "has_api_tokens_dep",
    "scaffold_cli_package",
    "validate_cli_name",
]

_MAKEFILE_MARKER = "# --- cli ---"
_API_TOKENS_KEY = "simple_module_api_tokens"
_DOCKERFILE_HOST_COPY = "COPY host/pyproject.toml host/"
_DOCKERFILE_CLI_COPY = "COPY cli/pyproject.toml cli/"
RESERVED_CLI_NAMES = frozenset({"smpy", "simple-module"})


def validate_cli_name(raw: str) -> str:
    """Validate and normalize a project CLI command name; reject framework-reserved names."""
    slug = to_kebab_case(validate_scaffold_name(raw))
    if slug in RESERVED_CLI_NAMES:
        raise InvalidScaffoldNameError(
            f"{slug!r} is reserved by the framework CLI; choose another name with --cli-name."
        )
    return slug


@dataclass(frozen=True)
class CliScaffoldResult:
    cli_name: str
    cli_dist_name: str
    cli_package: str
    created: tuple[Path, ...]
    skipped: tuple[Path, ...]
    workspace_updated: bool
    makefile_updated: bool
    has_api_tokens: bool


def _template_root() -> Path:
    base = importlib.resources.files("simple_module_cli")
    return Path(str(base / "templates" / "cli"))


def _render(template: Path, replacements: dict[str, str]) -> str:
    text = template.read_text(encoding="utf-8")
    for token, value in replacements.items():
        text = text.replace(token, value)
    return text


def _existing_cli_identity(cli_pyproject: Path) -> tuple[str, str, str] | None:
    """Return ``(cli_name, cli_dist_name, cli_package)`` from an existing ``cli/pyproject.toml``."""
    if not cli_pyproject.is_file():
        return None
    try:
        data = tomllib.loads(cli_pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    project = data.get("project")
    if not isinstance(project, dict):
        return None
    dist_name = project.get("name")
    scripts = project.get("scripts")
    if not isinstance(dist_name, str) or not isinstance(scripts, dict) or not scripts:
        return None
    cli_name, entry = next(iter(scripts.items()))
    if not isinstance(cli_name, str) or not isinstance(entry, str):
        return None
    pkg = entry.split(":", 1)[0].strip()
    if not pkg:
        return None
    return cli_name, dist_name, pkg


def _norm_dep_name(raw: str) -> str:
    head = raw.strip().replace("-", "_").lower()
    for sep in ("[", ">", "<", "=", "!", "~", ";", " "):
        head = head.split(sep, 1)[0]
    return head


def has_api_tokens_dep(host_pyproject: Path) -> bool:
    """True when ``simple_module_api_tokens`` is declared in ``host_pyproject``."""
    if not host_pyproject.is_file():
        return False
    try:
        data = tomllib.loads(host_pyproject.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return False
    deps = data.get("project", {}).get("dependencies")
    if not isinstance(deps, list):
        return False
    return any(_norm_dep_name(str(item)) == _API_TOKENS_KEY for item in deps)


def _wire_workspace_pyproject(root_pyproject: Path, cli_dist_name: str) -> bool:
    """Add ``cli`` as a uv workspace member and root dependency idempotently."""
    if not root_pyproject.is_file():
        return False
    doc = load_pyproject(root_pyproject)
    tool = doc.get("tool")
    uv_tbl = tool.get("uv") if isinstance(tool, dict) else None
    ws_tbl = uv_tbl.get("workspace") if isinstance(uv_tbl, dict) else None
    if not isinstance(ws_tbl, dict):
        return False

    changed = False
    members = ws_tbl.get("members")
    if isinstance(members, list) and "cli" not in members:
        members.append("cli")
        changed = True
    if write_dependency(doc, cli_dist_name, ""):
        changed = True
    if write_workspace_source(doc, cli_dist_name):
        changed = True
    if changed:
        save_pyproject(root_pyproject, doc)
    return changed


def _wire_makefile(makefile_path: Path, snippet: str) -> bool:
    """Append the CLI schema targets to ``Makefile`` unless already present."""
    existing = makefile_path.read_text(encoding="utf-8") if makefile_path.exists() else ""
    if _MAKEFILE_MARKER in existing or "cli-schema:" in existing:
        return False
    sep = "" if existing.endswith("\n") or not existing else "\n"
    makefile_path.write_text(existing + sep + snippet, encoding="utf-8")
    return True


def _wire_dockerfile(dockerfile_path: Path) -> bool:
    """Copy ``cli/pyproject.toml`` before the workspace ``uv sync`` layer in ``host.Dockerfile``."""
    if not dockerfile_path.is_file():
        return False
    text = dockerfile_path.read_text(encoding="utf-8")
    if _DOCKERFILE_CLI_COPY in text or _DOCKERFILE_HOST_COPY not in text:
        return False
    updated = text.replace(
        _DOCKERFILE_HOST_COPY,
        f"{_DOCKERFILE_HOST_COPY}\n{_DOCKERFILE_CLI_COPY}",
        1,
    )
    dockerfile_path.write_text(updated, encoding="utf-8")
    return True


def _detect_app_factory(host_dir: Path, *, flat: bool) -> str:
    """Return ``[host.]main:create_app`` when ``create_app`` exists, else ``[host.]main:app``."""
    module = "main" if flat else "host.main"
    main_py = host_dir / "main.py"
    if main_py.is_file():
        try:
            tree = ast.parse(main_py.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            return f"{module}:app"
        has_factory = any(
            isinstance(node, ast.FunctionDef) and node.name == "create_app" for node in tree.body
        )
        return f"{module}:create_app" if has_factory else f"{module}:app"
    return f"{module}:create_app"


def scaffold_cli_package(
    target: Path,
    *,
    app_name: str,
    framework_version: str,
    cli_name: str | None = None,
    flat: bool = False,
) -> CliScaffoldResult:
    """Materialize ``cli/``, Makefile targets, CI/release workflows, and workspace wiring.

    Idempotent: never overwrites an existing file, never duplicates workspace
    entries or Makefile targets.
    """
    existing = _existing_cli_identity(target / "cli" / "pyproject.toml")
    if existing is not None:
        cli_slug, cli_dist_name, cli_package = existing
        if cli_name is not None:
            requested = validate_cli_name(cli_name)
            if requested != cli_slug:
                raise InvalidScaffoldNameError(
                    f"cli/pyproject.toml already defines CLI {cli_slug!r}; "
                    f"refusing conflicting --cli-name {requested!r}."
                )
    else:
        cli_slug = validate_cli_name(cli_name if cli_name is not None else app_name)
        cli_package = f"{to_snake_case(cli_slug)}_cli"
        cli_dist_name = f"{cli_slug}-cli"

    pin = bool(framework_version) and framework_version != "*"
    remote_dep = (
        f"simple_module_remote=={framework_version}" if pin else "simple_module_remote>=0.1,<1.0"
    )
    host_dir = target if flat else target / "host"
    app_factory = _detect_app_factory(host_dir, flat=flat)
    uv_sync_cmd = "uv sync" if flat else "uv sync --all-packages"
    cli_run_cmd = f"uv run --project cli {cli_slug} --help" if flat else f"uv run {cli_slug} --help"

    replacements = {
        "{{HOST_NAME}}": app_name,
        "{{CLI_NAME}}": cli_slug,
        "{{CLI_DIST_NAME}}": cli_dist_name,
        "{{CLI_PACKAGE}}": cli_package,
        "{{REMOTE_DEP}}": remote_dep,
        "{{APP_FACTORY}}": app_factory,
        "{{UV_SYNC_CMD}}": uv_sync_cmd,
        "{{CLI_RUN_CMD}}": cli_run_cmd,
    }

    templates = _template_root()
    files: tuple[tuple[Path, Path], ...] = (
        (templates / "pyproject.toml.tpl", target / "cli" / "pyproject.toml"),
        (templates / "init.py.tpl", target / "cli" / cli_package / "__init__.py"),
        (templates / "defaults.toml", target / "cli" / cli_package / "defaults.toml"),
        (templates / "openapi.json.tpl", target / "cli" / cli_package / "openapi.json"),
        (templates / "README.md.tpl", target / "cli" / "README.md"),
        (templates / "ci.yml.tpl", target / ".github" / "workflows" / "cli.yml"),
        (templates / "release-cli.yml.tpl", target / ".github" / "workflows" / "release-cli.yml"),
    )

    created: list[Path] = []
    skipped: list[Path] = []
    for src, dest in files:
        if dest.exists():
            skipped.append(dest)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(_render(src, replacements), encoding="utf-8")
        created.append(dest)

    workspace_updated = (
        False if flat else _wire_workspace_pyproject(target / "pyproject.toml", cli_dist_name)
    )
    if not flat:
        _wire_dockerfile(target / "docker" / "host.Dockerfile")
    makefile_snippet = _render(templates / "Makefile.snippet.tpl", replacements)
    makefile_updated = _wire_makefile(target / "Makefile", makefile_snippet)
    host_pyproject = host_dir / "pyproject.toml"

    return CliScaffoldResult(
        cli_name=cli_slug,
        cli_dist_name=cli_dist_name,
        cli_package=cli_package,
        created=tuple(created),
        skipped=tuple(skipped),
        workspace_updated=workspace_updated,
        makefile_updated=makefile_updated,
        has_api_tokens=has_api_tokens_dep(host_pyproject),
    )
