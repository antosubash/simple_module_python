"""Tests for `smpy module verify` command orchestration."""

from __future__ import annotations

import subprocess

import pytest
import typer

MODULE_PYPROJECT = """\
[project]
name = "simple_module_my_feature"
version = "0.1.0"

[project.entry-points.simple_module]
my_feature = "my_feature.module:MyFeatureModule"
"""


@pytest.fixture
def module_root(tmp_path):
    (tmp_path / "pyproject.toml").write_text(MODULE_PYPROJECT, encoding="utf-8")
    return tmp_path


class TestRunVerify:
    async def test_runs_steps_in_order_and_succeeds(self, module_root):
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        calls: list[tuple[str, str]] = []

        def fake_runner(cmd, cwd=None, **kwargs):
            calls.append((" ".join(str(c) for c in cmd), str(cwd)))
            return subprocess.CompletedProcess(cmd, 0)

        run_verify(read_module_info(module_root), runner=fake_runner)

        joined = [c for c, _ in calls]
        assert any("sync" in c for c in joined)
        assert any("npm" in c and "install" in c for c in joined)
        assert any("smpy gen" in c for c in joined)
        assert any("vite build" in c for c in joined)
        # Step 6 invokes Vite directly rather than `npm run build`, avoiding a
        # second `simple_module_hosting typecheck` pass.
        assert not any("run build" in c for c in joined)
        assert sum("typecheck" in cmd for cmd in joined) == 1
        # order: sync < install < unified generation < typecheck < build
        idx = {
            key: next(i for i, c in enumerate(joined) if key in c)
            for key in ("sync", "install", "smpy gen", "typecheck", "vite build")
        }
        assert idx["sync"] < idx["install"] < idx["smpy gen"] < idx["typecheck"] < idx["vite build"]
        assert len(calls) == 5
        assert sum("smpy gen" in cmd for cmd in joined) == 1
        assert not any(
            step in cmd for cmd in joined for step in ("sync-js-deps", "gen-pages", "gen-i18n")
        )
        # npm steps run in client_app, uv steps in the host root
        host = str(module_root / ".smpy" / "verify-host")
        assert calls[idx["sync"]][1] == host
        assert calls[idx["install"]][1] == f"{host}/client_app"
        assert "--workspaces=false" in calls[idx["install"]][0]
        assert calls[idx["smpy gen"]][1] == host
        assert calls[idx["typecheck"]][1] == host
        assert "--installed-only" in calls[idx["typecheck"]][0]
        assert calls[idx["vite build"]][1] == f"{host}/client_app"
        assert "--no" in calls[idx["vite build"]][0]

    async def test_refreshes_api_types_only_for_a_module_that_has_them(self, module_root):
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        pages = module_root / "my_feature" / "pages"
        pages.mkdir(parents=True)
        calls: list[str] = []

        def fake_runner(cmd, cwd=None, **kwargs):
            calls.append(" ".join(str(c) for c in cmd))
            return subprocess.CompletedProcess(cmd, 0)

        run_verify(read_module_info(module_root), runner=fake_runner)
        assert not any("gen-types" in c for c in calls)

        (pages / "api.generated.ts").write_text("")
        calls.clear()
        run_verify(read_module_info(module_root), runner=fake_runner)
        gen = next(i for i, c in enumerate(calls) if "smpy gen" in c)
        types = next(i for i, c in enumerate(calls) if "gen-types --module my_feature" in c)
        assert gen < types < next(i for i, c in enumerate(calls) if "typecheck" in c)

    @pytest.mark.parametrize("exit_code", [0, 1])
    async def test_leaves_no_links_into_the_module(self, module_root, exit_code):
        """Hatch followed them and then built a wheel without the package."""
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        package = module_root / "my_feature"
        package.mkdir()
        (package / "module.py").write_text("x = 1\n")
        links = module_root / ".smpy/verify-host/client_app/.module-tsconfig/node_modules"

        def fake_runner(cmd, cwd=None, **kwargs):
            if "typecheck" not in cmd:
                return subprocess.CompletedProcess(cmd, 0)
            links.mkdir(parents=True, exist_ok=True)
            (links / "my_feature").symlink_to(package, target_is_directory=True)
            return subprocess.CompletedProcess(cmd, exit_code)

        info = read_module_info(module_root)
        if exit_code:
            with pytest.raises(typer.Exit):
                run_verify(info, runner=fake_runner)
        else:
            run_verify(info, runner=fake_runner)
        assert not links.parent.exists()
        assert (package / "module.py").read_text() == "x = 1\n"

    async def test_strips_virtual_env_from_subprocess_env(self, module_root, monkeypatch):
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        monkeypatch.setenv("VIRTUAL_ENV", "/caller/outer/.venv")
        monkeypatch.setenv("SM_VERIFY_SENTINEL", "keep-me")
        seen_envs: list[dict[str, str] | None] = []

        def fake_runner(cmd, cwd=None, env=None, **kwargs):
            seen_envs.append(env)
            return subprocess.CompletedProcess(cmd, 0)

        run_verify(read_module_info(module_root), runner=fake_runner)

        assert len(seen_envs) == 5
        for env in seen_envs:
            assert env is not None
            assert "VIRTUAL_ENV" not in env
            assert env.get("SM_VERIFY_SENTINEL") == "keep-me"

    async def test_module_npm_install_runs_first_when_package_json_exists(self, module_root):
        """The module's own node_modules must exist before the host build:
        esbuild resolves the module tsconfig's `extends` from there when pages
        compile out of the editable checkout."""
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        (module_root / "package.json").write_text("{}", encoding="utf-8")
        calls: list[tuple[str, str]] = []

        def fake_runner(cmd, cwd=None, **kwargs):
            calls.append((" ".join(str(c) for c in cmd), str(cwd)))
            return subprocess.CompletedProcess(cmd, 0)

        run_verify(read_module_info(module_root), runner=fake_runner)

        first_cmd, first_cwd = calls[0]
        assert "npm" in first_cmd and "install" in first_cmd
        assert first_cwd == str(module_root)

    async def test_failing_step_exits_nonzero_and_stops(self, module_root):
        from simple_module_cli.commands.module_cmd import run_verify
        from simple_module_cli.tooling._module_host import read_module_info

        calls = []

        def failing_runner(cmd, cwd=None, **kwargs):
            calls.append(cmd)
            rc = 1 if any("install" in str(c) for c in cmd) else 0
            return subprocess.CompletedProcess(cmd, rc)

        with pytest.raises(typer.Exit) as excinfo:
            run_verify(read_module_info(module_root), runner=failing_runner)
        assert excinfo.value.exit_code == 1
        assert len(calls) == 2  # uv sync + npm install, nothing after the failure


def test_run_typecheck_installed_only_ignores_unrelated_sibling_modules(tmp_path, monkeypatch):
    from simple_module_hosting.frontend import module_tsconfig

    sibling = tmp_path / "modules/other_mod"
    (sibling / "other_mod/pages").mkdir(parents=True)
    (sibling / "pyproject.toml").write_text("[project]\nname = 'simple_module_other'\n")
    (sibling / "other_mod/pages/Browse.tsx").write_text("export default () => null;")
    host_dir = tmp_path / "modules/my_mod/.smpy/verify-host/client_app"
    host_dir.mkdir(parents=True)
    (host_dir / "tsconfig.json").write_text("{}")

    monkeypatch.setattr(module_tsconfig.shutil, "which", lambda _n: "npx")
    monkeypatch.setattr(
        module_tsconfig.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["npx"], 0),
    )

    with pytest.raises(ValueError, match="uv sync --all-packages"):
        module_tsconfig.run_typecheck([], host_dir, tmp_path, installed_only=False)
    assert module_tsconfig.run_typecheck([], host_dir, tmp_path, installed_only=True) == 0
