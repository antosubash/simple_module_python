"""tomlkit edits for a host ``pyproject.toml`` — deps + [tool.uv.sources].

Format-preserving: comments and layout in the host file survive the edit.
Callers write nothing until resolution has succeeded (spec §6): build the
document in memory, then ``save_pyproject`` once.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import Array, Comment, Table

from simple_module_cli.sources.git_source import RefInfo
from simple_module_cli.sources.requirements import parse_requirement

__all__ = [
    "dep_constraint",
    "git_sources",
    "has_git_sources",
    "load_pyproject",
    "save_pyproject",
    "write_dependency",
    "write_git_source",
    "write_path_source",
    "write_workspace_source",
]


def load_pyproject(path: Path) -> tomlkit.TOMLDocument:
    return tomlkit.parse(path.read_text(encoding="utf-8"))


def save_pyproject(path: Path, doc: tomlkit.TOMLDocument) -> None:
    path.write_text(tomlkit.dumps(doc), encoding="utf-8")


def _dependencies(doc: tomlkit.TOMLDocument) -> Array:
    project = doc.get("project")
    if not isinstance(project, (dict, Table)):
        raise ValueError("pyproject has no [project] table")
    deps = project.get("dependencies")
    if not isinstance(deps, (list, Array)):
        deps = tomlkit.array()
        deps.multiline(True)
        project["dependencies"] = deps
    return deps


def _dep_index(deps: Array, dist_name: str) -> int | None:
    key = dist_name.replace("-", "_").lower()
    for i, raw in enumerate(deps):
        text = str(raw).strip().replace("-", "_").lower()
        head = text
        for sep in ("[", ">", "<", "=", "!", "~", ";", " "):
            head = head.split(sep, 1)[0]
        if head == key:
            return i
    return None


def dep_constraint(doc: tomlkit.TOMLDocument, dist_name: str) -> str | None:
    deps = _dependencies(doc)
    idx = _dep_index(deps, dist_name)
    if idx is None:
        return None
    parsed = parse_requirement(str(deps[idx]))
    if parsed is None or not parsed.clauses:
        return None
    return ",".join(f"{op}{version}" for op, version in parsed.clauses)


def write_dependency(
    doc: tomlkit.TOMLDocument,
    dist_name: str,
    constraint: str,
    *,
    keep_extras_and_marker: bool = False,
) -> bool:
    """Write ``dist_name`` + ``constraint``, replacing any existing declaration.

    ``keep_extras_and_marker`` is for version bumps (``smpy update``): the
    existing extras and environment marker survive and only the version
    changes (#735). ``smpy add`` writes the declaration it was given.
    """
    deps = _dependencies(doc)
    entry = f"{dist_name}{constraint}"
    idx = _dep_index(deps, dist_name)
    if idx is None:
        deps.append(entry)
        return True
    if keep_extras_and_marker:
        parsed = parse_requirement(str(deps[idx]))
        if parsed:
            entry = f"{dist_name}{parsed.extras}{constraint}{parsed.marker}"
    if str(deps[idx]).strip() == entry:
        return False
    deps[idx] = entry
    return True


def _uv_sources(doc: tomlkit.TOMLDocument) -> Table:
    tool = doc.setdefault("tool", tomlkit.table(is_super_table=True))
    uv = tool.setdefault("uv", tomlkit.table(is_super_table=True))
    if "sources" in uv:
        return uv["sources"]
    sources = tomlkit.table()
    uv["sources"] = sources
    _keep_comments_above_next_table(uv)
    return sources


def _keep_comments_above_next_table(container: Table) -> None:
    """Move the last entry of ``container`` ahead of the comments that precede the next table.

    A comment block between a table and the one after it belongs to that next
    table, but tomlkit stores it at the end of the first table's body, so an
    entry appended there would sit between the comment and its subject.
    """
    body = container.value.body
    last = len(body) - 1
    first = last
    while first > 0 and body[first - 1][0] is None:
        first -= 1
    if any(isinstance(item, Comment) for _, item in body[first:last]):
        body.insert(first, body.pop(last))


def _set_source(doc: tomlkit.TOMLDocument, dist_name: str, src: Any) -> bool:
    """Write ``src`` under ``[tool.uv.sources]``; False when already identical."""
    sources = _uv_sources(doc)
    if dist_name in sources and dict(sources[dist_name]) == dict(src):
        return False
    existed = dist_name in sources
    sources[dist_name] = src
    if not existed:
        _keep_comments_above_next_table(sources)
    return True


def write_git_source(
    doc: tomlkit.TOMLDocument,
    dist_name: str,
    *,
    url: str,
    ref_info: RefInfo,
    subdirectory: str | None,
) -> bool:
    src = tomlkit.inline_table()
    src["git"] = url
    if ref_info.kind in ("tag", "branch", "rev") and ref_info.value:
        src[ref_info.kind] = ref_info.value
    if subdirectory:
        src["subdirectory"] = subdirectory
    return _set_source(doc, dist_name, src)


def write_path_source(doc: tomlkit.TOMLDocument, dist_name: str, *, path: str) -> bool:
    src = tomlkit.inline_table()
    src["path"] = path
    src["editable"] = True
    return _set_source(doc, dist_name, src)


def write_workspace_source(doc: tomlkit.TOMLDocument, dist_name: str) -> bool:
    """``dist = { workspace = true }`` — required for uv workspace members."""
    src = tomlkit.inline_table()
    src["workspace"] = True
    return _set_source(doc, dist_name, src)


def _sources_dict(doc: tomlkit.TOMLDocument) -> dict[str, Any]:
    tool = doc.get("tool")
    if not isinstance(tool, dict):
        return {}
    uv = tool.get("uv")
    if not isinstance(uv, dict):
        return {}
    sources = uv.get("sources")
    return dict(sources) if isinstance(sources, dict) else {}


def git_sources(doc: tomlkit.TOMLDocument) -> dict[str, dict]:
    return {
        name: dict(src)
        for name, src in _sources_dict(doc).items()
        if isinstance(src, dict) and "git" in src
    }


def has_git_sources(doc: tomlkit.TOMLDocument) -> bool:
    return bool(git_sources(doc))
