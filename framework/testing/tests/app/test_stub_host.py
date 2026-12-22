"""Tests outside any host fall back to the packaged stub host."""

import os

import pytest
from simple_module_test.app._stub_host import STUB_HOST, use_stub_host_without_a_host


@pytest.fixture(autouse=True)
def _no_project_root(monkeypatch):
    monkeypatch.setenv("SM_PROJECT_ROOT", "")  # restored afterwards, whatever the call sets
    monkeypatch.delenv("SM_PROJECT_ROOT")


def test_a_lone_module_repo_gets_the_stub(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("")
    monkeypatch.chdir(tmp_path)
    use_stub_host_without_a_host()
    assert os.environ["SM_PROJECT_ROOT"] == str(STUB_HOST)
    assert (STUB_HOST / "templates/index.html").is_file()
    assert (STUB_HOST / "alembic.ini").is_file()


@pytest.mark.parametrize("marker", ["host/alembic.ini", "alembic.ini", "host/templates/x"])
def test_a_real_host_is_left_alone(tmp_path, monkeypatch, marker):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / marker).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / marker).write_text("")
    monkeypatch.chdir(tmp_path)
    use_stub_host_without_a_host()
    assert "SM_PROJECT_ROOT" not in os.environ


def test_an_explicit_root_wins(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SM_PROJECT_ROOT", "/elsewhere")
    use_stub_host_without_a_host()
    assert os.environ["SM_PROJECT_ROOT"] == "/elsewhere"
