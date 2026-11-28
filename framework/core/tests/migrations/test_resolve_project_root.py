"""Tests for ``simple_module_core.migrations.support.resolve_project_root``."""

from __future__ import annotations

from pathlib import Path

from simple_module_core.migrations.support import resolve_alembic_ini, resolve_project_root


def test_resolve_project_root_finds_markers_when_cwd_is_home(monkeypatch, tmp_path: Path) -> None:
    """When cwd == $HOME (e.g. Docker /app), its own project markers still match (#1281)."""
    home_repo = tmp_path / "app"
    (home_repo / "host").mkdir(parents=True)
    (home_repo / "host" / "alembic.ini").touch()
    fallback = tmp_path / "venv-lib"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home_repo))
    monkeypatch.chdir(home_repo)

    assert resolve_project_root(fallback=fallback) == home_repo


def test_resolve_project_root_finds_flat_alembic_when_cwd_is_home(
    monkeypatch, tmp_path: Path
) -> None:
    home_repo = tmp_path / "app"
    home_repo.mkdir()
    (home_repo / "alembic.ini").touch()
    fallback = tmp_path / "venv-lib"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home_repo))
    monkeypatch.chdir(home_repo)

    assert resolve_project_root(fallback=fallback) == home_repo


def test_resolve_project_root_falls_back_when_cwd_is_home_without_markers(
    monkeypatch, tmp_path: Path
) -> None:
    """When cwd == $HOME has no markers, discovery must not cross above $HOME."""
    (tmp_path / "alembic.ini").touch()
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    fallback = tmp_path / "fallback"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(home_dir)

    assert resolve_project_root(fallback=fallback) == fallback
    assert resolve_alembic_ini() is None


def test_resolve_project_root_does_not_promote_home_named_host(monkeypatch, tmp_path: Path) -> None:
    """Even when $HOME is named ``host``, discovery must not promote to its parent."""
    (tmp_path / "pyproject.toml").touch()
    home_host = tmp_path / "host"
    home_host.mkdir()
    (home_host / "alembic.ini").touch()
    fallback = tmp_path / "fallback"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home_host))
    monkeypatch.chdir(home_host)

    assert resolve_project_root(fallback=fallback) == home_host


def test_resolve_project_root_respects_walk_limit_on_host_parent_promotion(
    monkeypatch, tmp_path: Path
) -> None:
    """A ``host/alembic.ini`` at depth 4 must not promote to a parent at depth 5."""
    (tmp_path / "pyproject.toml").touch()
    host_dir = tmp_path / "host"
    sub = host_dir / "a" / "b" / "c" / "d"
    sub.mkdir(parents=True)
    (host_dir / "alembic.ini").touch()
    fallback = tmp_path / "fallback"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "unrelated-home"))
    monkeypatch.chdir(sub)

    assert resolve_project_root(fallback=fallback) == host_dir


def test_resolve_project_root_does_not_walk_up_into_home(monkeypatch, tmp_path: Path) -> None:
    """A subdirectory under $HOME must not pick up ~/.env as a project root."""
    home_dir = tmp_path / "home"
    sub_dir = home_dir / "scratch"
    sub_dir.mkdir(parents=True)
    (home_dir / ".env").touch()
    fallback = tmp_path / "fallback"
    fallback.mkdir()

    monkeypatch.delenv("SM_PROJECT_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.chdir(sub_dir)

    assert resolve_project_root(fallback=fallback) == fallback
