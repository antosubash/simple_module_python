"""The plugin keeps file_storage's default ``./uploads`` out of the project under test."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("file_storage")


def test_default_root_is_a_temp_directory(tmp_path_factory):
    from file_storage.core.settings import FileStorageSettings

    root = FileStorageSettings().resolved_fs_root()
    assert root != (Path.cwd() / "uploads").resolve()
    assert root.is_dir()
    assert root.is_relative_to(tmp_path_factory.getbasetemp())
    assert FileStorageSettings().resolved_fs_root() == root  # stable within one test


def test_an_explicit_root_is_respected(tmp_path):
    from file_storage.core.settings import FileStorageSettings

    chosen = tmp_path / "mine"
    settings = FileStorageSettings(fs_root_path=str(chosen))
    assert settings.resolved_fs_root() == chosen.resolve()
