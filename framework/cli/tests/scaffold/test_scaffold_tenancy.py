"""``create_module(tenancy=...)`` and ``smpy create-module --tenancy`` (tenant-scoped samples)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from simple_module_cli.cli import app
from simple_module_cli.scaffold._env import (
    app_multi_tenant,
    find_env_root,
    resolve_module_tenancy,
)
from simple_module_cli.scaffold.scaffolding import create_module
from typer.testing import CliRunner

from framework.cli.tests.scaffold.test_scaffold_lint_tooling import _ruff

_MARKERS = ("MultiTenantMixin", "require_tenant", "tenant_role", "tenant_client")
_ROOT_PYPROJECT = Path(__file__).resolve().parents[4] / "pyproject.toml"


def _texts(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.suffix in {".py", ".json", ".toml", ".md", ".ts", ".tsx"}
    }


def _scaffold(tmp_path: Path, name: str, **kwargs) -> Path:
    return create_module(tmp_path / name, "orders", standalone=False, **kwargs)


def test_default_and_explicit_off_are_identical_and_carry_no_tenancy(tmp_path):
    default = _texts(_scaffold(tmp_path, "default"))
    explicit = _texts(_scaffold(tmp_path, "explicit", tenancy=False))
    assert default == explicit
    blob = "\n".join(default.values())
    for marker in _MARKERS:
        assert marker not in blob
    assert "orders/web/endpoints/api.py" not in {k for k in default if "tenan" in default[k]}
    assert "tests/web/crud/test_orders_isolation.py" not in default
    assert "router = APIRouter()\n" in default["orders/web/endpoints/api.py"]
    assert "class Order(Base, AuditMixin, table=True)" in default["orders/models.py"]


def test_tenancy_scopes_the_model_routers_permissions_and_tests(tmp_path):
    files = _texts(_scaffold(tmp_path, "tenant", tenancy=True))
    assert "import AuditMixin, MultiTenantMixin\n" in files["orders/models.py"]
    assert "(Base, AuditMixin, MultiTenantMixin, table=True)" in files["orders/models.py"]
    for router in ("api", "views"):
        text = files[f"orders/web/endpoints/{router}.py"]
        assert "from simple_module_hosting.pipeline.tenancy import require_tenant\n" in text
        assert "router = APIRouter(dependencies=[Depends(require_tenant())])" in text
    module = files["orders/module.py"]
    assert "registry.map_role(tenant_role(TenantRole.MEMBER), [Permissions.VIEW])" in module
    assert "registry.map_role(tenant_role(role), list(Permissions))" in module
    isolation = files["tests/web/crud/test_orders_isolation.py"]
    for verb in ("get_all", "get_by_id", "update", "delete", ".put(", ".delete(", "tenant_client"):
        assert verb in isolation
    assert "tenant_context" in isolation
    assert "tenant_client" in files["tests/web/crud/test_orders_crud.py"]
    assert "importorskip" in files["tests/conftest.py"]


def test_tenancy_leaves_a_clean_formatted_package(tmp_path):
    root = _scaffold(tmp_path, "tenant", tenancy=True)
    for args in (["check"], ["format", "--check"]):
        result = subprocess.run(
            [_ruff(), *args, str(root)], capture_output=True, text=True, timeout=30
        )
        assert result.returncode == 0, result.stdout + result.stderr


def _shim_dist(tmp_path: Path) -> Path:
    """A dist-info on ``sys.path`` so entry-point discovery finds the unbuilt module."""
    info = tmp_path / "shim" / "simple_module_orders-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: simple_module_orders\nVersion: 0.1.0\n"
    )
    (info / "entry_points.txt").write_text("[simple_module]\norders = orders.module:OrdersModule\n")
    return info.parent


@pytest.mark.parametrize("tenancy", [False, True])
def test_scaffolded_tests_pass_and_doctor_agrees(tmp_path, tenancy):
    root = _scaffold(tmp_path, "mod", tenancy=tenancy)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(_shim_dist(tmp_path))])}
    # From the repo root, whose ``host/`` supplies the Inertia templates an app needs.
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(root / "tests"),
            "-q",
            "-p",
            "no:cacheprovider",
            "-o",
            "asyncio_mode=auto",
        ],
        cwd=_ROOT_PYPROJECT.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    doctor = subprocess.run(
        [
            sys.executable,
            "-c",
            "from orders.module import OrdersModule\n"
            "from simple_module_core.diagnostics._tenant_scope import check_unscoped_tables\n"
            "found = check_unscoped_tables([OrdersModule()], multi_tenant=True)\n"
            "print([d.code for d in found])",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert doctor.stdout.strip() == ("[]" if tenancy else "['SM038']"), doctor.stderr


# ── which way a module goes when no flag is given ─────────────────────────


@pytest.mark.parametrize(
    ("flag", "env", "dotenv", "example", "expected"),
    [
        (True, {}, None, None, (True, False)),
        (False, {"SM_MULTI_TENANT": "true"}, None, None, (False, True)),
        (None, {"SM_MULTI_TENANT": "true"}, "SM_MULTI_TENANT=false\n", None, (True, True)),
        (None, {"SM_MULTI_TENANT": "false"}, "SM_MULTI_TENANT=true\n", None, (False, False)),
        (None, {}, "SM_MULTI_TENANT=true\n", "SM_MULTI_TENANT=false\n", (True, True)),
        (None, {}, "SM_MULTI_TENANT=false\n", "SM_MULTI_TENANT=true\n", (False, False)),
        (None, {}, None, "SM_MULTI_TENANT=true\n", (True, True)),
        (None, {}, "# nothing here\n", "SM_MULTI_TENANT=true\n", (True, True)),
        (None, {"SM_MULTI_TENANT": ""}, None, "SM_MULTI_TENANT=true\n", (True, True)),
        (None, {}, 'SM_MULTI_TENANT="True"\n', None, (True, True)),
        (None, {}, "SM_MULTI_TENANT=true  # one row set per organisation\n", None, (True, True)),
        (None, {}, "export SM_MULTI_TENANT=true\n", None, (True, True)),
        (None, {"SM_MULTI_TENANT": "y"}, None, None, (True, True)),
        (None, {}, None, None, (False, False)),
    ],
)
def test_flag_resolution_precedence(tmp_path, flag, env, dotenv, example, expected):
    if dotenv is not None:
        (tmp_path / ".env").write_text(dotenv)
    if example is not None:
        (tmp_path / ".env.example").write_text(example)
    assert resolve_module_tenancy(flag, tmp_path, env) == expected


def test_without_an_app_only_the_process_env_counts():
    assert app_multi_tenant(None, {"SM_MULTI_TENANT": "1"}) is True
    assert app_multi_tenant(None, {}) is False


def _invoke(tmp_path, monkeypatch, *args, env=None, dotenv=None):
    monkeypatch.delenv("SM_MULTI_TENANT", raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    (tmp_path / "pyproject.toml").write_text("[tool.uv.workspace]\nmembers = []\n")
    if dotenv is not None:
        (tmp_path / ".env.example").write_text(dotenv)
    dest = tmp_path / "modules" / "orders"
    result = CliRunner().invoke(app, ["create-module", "orders", "--dest", str(dest), *args])
    return result, dest


def test_cli_follows_a_multi_tenant_app(tmp_path, monkeypatch):
    result, dest = _invoke(tmp_path, monkeypatch, dotenv="SM_MULTI_TENANT=true\n")
    assert result.exit_code == 0, result.output
    assert "Tenant-scoped" in result.output
    assert "--no-tenancy" in result.output
    assert "MultiTenantMixin" in (dest / "orders/models.py").read_text()


def test_cli_follows_a_flat_multi_tenant_app(tmp_path, monkeypatch):
    """A ``smpy new --flat`` app has no uv workspace to find its root by."""
    monkeypatch.delenv("SM_MULTI_TENANT", raising=False)
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'flat'\n")
    (tmp_path / ".env.example").write_text("SM_MULTI_TENANT=true\n")
    dest = tmp_path / "modules" / "orders"
    result = CliRunner().invoke(app, ["create-module", "orders", "--dest", str(dest)])
    assert result.exit_code == 0, result.output
    assert "MultiTenantMixin" in (dest / "orders/models.py").read_text()


def test_env_root_stops_at_a_repo_boundary(tmp_path):
    (tmp_path / ".env.example").write_text("SM_MULTI_TENANT=true\n")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert find_env_root(repo / "modules") is None
    assert find_env_root(tmp_path / "modules") == tmp_path


def test_cli_no_tenancy_in_a_tenant_app_warns_that_rows_are_shared(tmp_path, monkeypatch):
    result, dest = _invoke(tmp_path, monkeypatch, "--no-tenancy", dotenv="SM_MULTI_TENANT=true\n")
    assert result.exit_code == 0, result.output
    assert "shared by all organisations" in result.output
    assert "MultiTenantMixin" not in (dest / "orders/models.py").read_text()


def test_cli_single_tenant_app_stays_silent_and_unscoped(tmp_path, monkeypatch):
    result, dest = _invoke(tmp_path, monkeypatch, dotenv="SM_MULTI_TENANT=false\n")
    assert result.exit_code == 0, result.output
    assert "Tenant-scoped" not in result.output
    assert "shared by all organisations" not in result.output
    assert "MultiTenantMixin" not in (dest / "orders/models.py").read_text()


def test_cli_explicit_tenancy_in_a_single_tenant_app(tmp_path, monkeypatch):
    result, dest = _invoke(tmp_path, monkeypatch, "--tenancy", env={"SM_MULTI_TENANT": "false"})
    assert result.exit_code == 0, result.output
    assert "MultiTenantMixin" in (dest / "orders/models.py").read_text()


def test_cli_never_prints_the_env_value(tmp_path, monkeypatch):
    result, _ = _invoke(tmp_path, monkeypatch, dotenv="SM_MULTI_TENANT=very-secret-yes\n")
    assert "very-secret-yes" not in result.output


@pytest.mark.parametrize("tenancy", [False, True])
def test_new_app_scaffolds_the_sample_module_to_match(tmp_path, tenancy):
    flag = "--tenancy" if tenancy else "--no-tenancy"
    result = CliRunner().invoke(
        app,
        [
            "new",
            "probe",
            "--dest",
            str(tmp_path / "probe"),
            flag,
            "--yes",
            "--no-install",
            "--no-cli",
        ],
    )
    assert result.exit_code == 0, result.output
    models = (tmp_path / "probe/modules/hello/hello/models.py").read_text()
    assert ("MultiTenantMixin" in models) is tenancy
    isolation = tmp_path / "probe/modules/hello/tests/web/crud/test_hello_isolation.py"
    assert isolation.exists() is tenancy
