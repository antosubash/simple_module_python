"""Keep file_storage's default upload directory out of the project under test.

``FileStorageSettings.fs_root_path`` defaults to ``./uploads``, resolved
against the working directory, so a test that stores a file through the
default filesystem backend would write into the app's real ``./uploads``.
This autouse fixture resolves that *default* to a per-test temp directory. A
test that sets ``fs_root_path`` itself (to ``tmp_path`` or anything else) is
untouched, and a project without ``simple_module_file_storage`` is unaffected.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_upload_root(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    try:
        from file_storage.core.constants import DEFAULT_FS_ROOT
        from file_storage.core.settings import FileStorageSettings
    except ImportError:
        yield
        return

    original = FileStorageSettings.resolved_fs_root
    temp_root: Path | None = None

    def resolved_fs_root(self: FileStorageSettings) -> Path:
        nonlocal temp_root
        if self.fs_root_path != DEFAULT_FS_ROOT:
            return original(self)
        if temp_root is None:
            temp_root = tmp_path_factory.mktemp("uploads")
        return temp_root

    # Not the shared ``monkeypatch`` fixture: an autouse fixture requesting it
    # would make it set up before ``app`` and tear down after it, so a test's
    # own patches would still be active while ``app`` shuts down.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(FileStorageSettings, "resolved_fs_root", resolved_fs_root)
        yield
