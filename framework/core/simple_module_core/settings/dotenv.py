"""Minimal ``.env`` parser + env-var helpers — dependency-free.

Also holds ``absolutize_sqlite_url``, which anchors a relative SQLite
``SM_DATABASE_URL`` at the project root for both the app and the doctor CLI.

Used in places that can't or shouldn't pull in ``pydantic-settings`` (the
diagnostics CLI runs before the host package is imported; the users-module
bootstrap runs after settings are constructed and needs to read values that
``UsersSettings`` deliberately omits from ``env_file``).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

BOOL_LITERALS_TRUE = frozenset({"1", "true", "t", "yes", "y", "on"})
BOOL_LITERALS_FALSE = frozenset({"0", "false", "f", "no", "n", "off"})

# How many parent directories to probe for a `.env` above the cwd. One level
# covers the workspace layout (`host/` → root); a couple more cover running
# from `modules/<name>/`. Bounded so an unrelated `.env` far up the tree
# (e.g. in $HOME) is never picked up by accident.
_ENV_WALK_LIMIT = 4


def find_env_file() -> Path:
    """Locate the project ``.env`` regardless of which subdirectory runs us.

    ``$SM_PROJECT_ROOT/.env`` wins when set. Otherwise walk up from the cwd:
    the web process chdirs to the workspace root so this finds ``./.env``
    immediately, while a CLI invoked from ``host/`` or ``modules/<name>/``
    finds the same file its app uses instead of silently loading nothing.
    When the walk hits a project-root marker (``.git`` / ``.env.example``)
    without finding a ``.env``, the returned path is ``<root>/.env`` — it may
    not exist, but its *parent* still anchors relative sqlite paths at the
    project root (a fresh scaffold has ``.env.example`` before any ``.env``).
    Falls back to a cwd-relative ``Path(".env")`` when nothing is found.

    This is the one .env-resolution convention for the whole ecosystem: the
    settings layer (``BootstrapSettings``) and every out-of-process tool
    (diagnostics CLI, worker entrypoints, users bootstrap) resolve through
    here, so they can never disagree about which file is in effect. Compare
    ``_project_root.resolve_project_root`` in the hosting package — a
    separate walk that anchors the static/i18n root instead; the two are
    kept distinct on purpose (see that function's docstring).
    """
    explicit = os.environ.get("SM_PROJECT_ROOT")
    if explicit:
        return Path(explicit) / ".env"
    current = Path.cwd()
    try:
        home: Path | None = Path.home()
    except RuntimeError:
        # $HOME unset and no passwd entry for the UID (rootless containers,
        # some CI sandboxes) — Path.home() can't resolve. Skip the
        # home-boundary check rather than crash; the walk is still bounded
        # by _ENV_WALK_LIMIT and the world-writable-dir guard below.
        home = None
    for candidate in (current, *current.parents[:_ENV_WALK_LIMIT]):
        if home is not None and candidate == home:
            break
        # Never probe a shared world-writable ancestor (/tmp, /var/tmp):
        # its `.env` could belong to anyone — including another local user —
        # and callers merge every key of the discovered file into os.environ.
        # The starting cwd itself is exempt: running *from* such a directory
        # keeps the pre-existing "load the cwd's .env" behavior via the fallback.
        if candidate != current and _is_world_writable_dir(candidate):
            break
        env = candidate / ".env"
        if env.is_file():
            return env
        # A `.git` or `.env.example` marks a project root: never ascend past
        # one, or a nested checkout (a git worktree, a repo inside another
        # repo, a fresh scaffold — which ships `.env.example` before any
        # `.git` exists) would silently load the *outer* project's `.env`.
        # The boundary directory IS the project root, so anchor there: a
        # fresh scaffold with only `.env.example` must still resolve
        # relative sqlite paths against its root, not the caller's cwd.
        if (candidate / ".git").exists() or (candidate / ".env.example").is_file():
            return candidate / ".env"
    return Path(".env")


def _is_world_writable_dir(path: Path) -> bool:
    """True for shared scratch dirs like ``/tmp`` (world-writable, sticky or not)."""
    try:
        mode = path.stat().st_mode
    except OSError:
        return False
    return bool(mode & 0o002)


def parse_dotenv(path: Path | None = None) -> dict[str, str]:
    """Parse a ``.env`` file into a dict. Empty dict if the file is missing.

    Values surrounded by matching single or double quotes have the quotes
    stripped. Does *not* handle escapes, ``export KEY=…``, or multiline
    values — keep the file simple. Does *not* mutate ``os.environ``; the
    caller decides whether to merge.

    Without ``path``, resolves via :func:`find_env_file` — the convention
    used by every tool in this repo.
    """
    if path is None:
        path = find_env_file()
    if not path.is_file():
        return {}
    parsed: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        parsed[key.strip()] = value.strip().strip('"').strip("'")
    return parsed


def load_dotenv_into_environ(path: Path | None = None) -> None:
    """Merge ``parse_dotenv(path)`` into ``os.environ`` via ``setdefault``.

    Same precedence as the web process under uvicorn: real environment wins
    over file values. Worker entrypoints call this before importing settings.
    """
    for key, value in parse_dotenv(path).items():
        os.environ.setdefault(key, value)


def _lookup_case_insensitive(mapping: Mapping[str, str], name: str) -> str | None:
    if name in mapping:
        return mapping[name]
    target = name.upper()
    for key, value in mapping.items():
        if key.upper() == target:
            return value
    return None


def resolve_database_url(default: str = "sqlite+aiosqlite:///./app.db") -> str:
    """Resolve ``SM_DATABASE_URL`` (env > ``.env`` > default, case-insensitively)."""
    url = _lookup_case_insensitive(os.environ, "SM_DATABASE_URL")
    if url is None:
        url = _lookup_case_insensitive(parse_dotenv(), "SM_DATABASE_URL")
    return absolutize_sqlite_url(url or default, anchor=find_env_file().parent)


def env_str(name: str, default: str) -> str:
    """Return ``$name`` if set and non-empty, else ``default``."""
    value = os.environ.get(name, "").strip()
    return value or default


def env_bool(name: str, default: bool = False) -> bool:
    """Parse ``$name`` as a boolean, returning ``default`` when unset/blank."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in BOOL_LITERALS_TRUE:
        return True
    if raw in BOOL_LITERALS_FALSE:
        return False
    return default


def absolutize_sqlite_url(url: str, *, anchor: Path) -> str:
    """Rewrite a relative sqlite path to an absolute one under ``anchor``.

    ``sqlite+aiosqlite:///./host/app.db`` means "relative to the project
    root" by convention, but SQLAlchemy resolves it against the process cwd
    — correct in the web process (which chdirs) and silently wrong in every
    CLI run from a subdirectory. Absolute paths (``:////...``), ``:memory:``,
    SQLite URI-mode paths (``file:...?uri=true``), and non-sqlite URLs pass
    through untouched.
    """
    if not url.startswith("sqlite"):
        return url
    scheme, sep, rest = url.partition(":///")
    if not sep or not rest or rest.startswith(("/", ":memory:", "file:")):
        return url
    path_part, query_sep, query = rest.partition("?")
    resolved = (anchor / path_part).resolve()
    return f"{scheme}:///{resolved}{query_sep}{query}"
