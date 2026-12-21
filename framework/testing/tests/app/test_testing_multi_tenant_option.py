"""``sm_test_multi_tenant`` lets an app's tests run with the tenancy the app has."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

_TEST = (
    "def test_flag(settings):\n"
    "    assert settings.multi_tenant is {expected}\n"
    "    assert settings.auth_provider == 'users'\n"
)


def _run(project, ini: str, expected: bool):
    (project / "pyproject.toml").write_text(f"[tool.pytest.ini_options]\n{ini}")
    (project / "test_flag.py").write_text(_TEST.format(expected=expected))
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "SM_PROJECT_ROOT")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:randomly"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    ("ini", "expected"),
    [
        ("", True),  # the public default is unchanged
        ("sm_test_multi_tenant = true\n", True),
        ("sm_test_multi_tenant = false\n", False),
    ],
)
def test_settings_fixture_follows_the_pytest_option(tmp_path, ini, expected):
    result = _run(tmp_path, ini, expected)
    assert result.returncode == 0, result.stdout + result.stderr
