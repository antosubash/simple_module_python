import os
from pathlib import Path

import pytest
from simple_module_remote.config.credentials import (
    CredentialError,
    CredentialStore,
    StoredCredential,
)

CLI = "smdev"
SECRET = "s3cr3t-token-value"
ORIGIN = "https://app.example.com"


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_keyring) -> CredentialStore:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return CredentialStore(CLI, backend=fail_keyring)


def test_unreadable_file_says_delete(store: CredentialStore, monkeypatch) -> None:
    """A read error on credentials.toml keeps the corrupt-file recovery hint."""
    store.put("prod", StoredCredential(SECRET, ORIGIN))
    real_fdopen = os.fdopen

    class Failing:
        def __init__(self, fd: int, mode: str) -> None:
            self._handle = real_fdopen(fd, mode)

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            self._handle.close()

        def fileno(self) -> int:
            return self._handle.fileno()

        def read(self) -> bytes:
            raise OSError("EIO")

    monkeypatch.setattr("simple_module_remote.config._file_store.os.fdopen", Failing)
    with pytest.raises(CredentialError, match="delete it"):
        store.get("prod")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFOs only")
def test_fifo_at_credentials_toml_is_refused_without_blocking(
    store: CredentialStore, tmp_path: Path
) -> None:
    cfg_dir = tmp_path / CLI
    cfg_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.mkfifo(cfg_dir / "credentials.toml", 0o600)
    with pytest.raises(CredentialError, match="not a regular file"):
        store.get("prod")


def test_still_loose_dir_is_refused_on_write(store: CredentialStore, tmp_path: Path, monkeypatch):
    cfg_dir = tmp_path / CLI
    cfg_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    cfg_dir.chmod(0o755)
    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    with pytest.raises(CredentialError, match="not private"):
        store.put("prod", StoredCredential(SECRET, ORIGIN))


def test_save_config_and_file_store_fsync_file_and_parent_dir(
    store: CredentialStore, tmp_path: Path, monkeypatch
) -> None:
    from simple_module_remote.config.environments import Config, Environment, save_config

    fsynced: list[int] = []
    real_fsync = os.fsync

    def record_fsync(fd: int) -> None:
        fsynced.append(fd)
        real_fsync(fd)

    monkeypatch.setattr("os.fsync", record_fsync)
    cfg = Config(
        current="prod",
        envs={"prod": Environment("prod", ORIGIN)},
        user_envs={"prod"},
    )
    save_config(CLI, cfg)
    assert len(fsynced) >= 2  # temp file + parent directory

    fsynced.clear()
    store.put("prod", StoredCredential(SECRET, ORIGIN))
    assert len(fsynced) >= 2  # temp file + parent directory
