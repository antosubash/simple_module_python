"""Run the API and Vite together; every child has an owned process group."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Annotated

import typer

from simple_module_cli.commands.gen_cmd import client_app_dir, run_generation
from simple_module_cli.migrations._migration_support import resolve_project_root


def check_port(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", port))


def choose_vite_port(requested: int | None, *, api_port: int) -> int:
    if requested == api_port:
        raise ValueError("Vite and API ports must differ")
    if requested is not None:
        try:
            check_port(requested)
        except OSError as exc:
            raise ValueError(f"Vite port {requested} is unavailable: {exc}") from exc
        return requested
    for port in range(5050, 65536):
        if port == api_port:
            continue
        try:
            check_port(port)
        except OSError:
            continue
        return port
    raise ValueError("No free Vite port found")


def stop_children(children: list[subprocess.Popen]) -> None:
    for child in children:
        with suppress(OSError):
            if os.name == "nt":
                child.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(child.pid, signal.SIGTERM)
    deadline = time.monotonic() + 5
    for child in children:
        with suppress(OSError, subprocess.TimeoutExpired):
            child.wait(timeout=max(0, deadline - time.monotonic()))
    for child in children:
        # A reloader or npm may exit before its descendants. Target only the
        # owned group/tree, even when its leader was reaped; never search by port/name.
        try:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(child.pid)],
                        check=True,
                        capture_output=True,
                        timeout=5,
                    )
                except (OSError, subprocess.SubprocessError):
                    child.terminate()
                    raise
            else:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError) as exc:
            typer.echo(f"warning: could not stop process tree {child.pid}: {exc}", err=True)
        try:
            child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired) as exc:
            typer.echo(f"warning: could not reap child {child.pid}: {exc}", err=True)


def apply_dev_public_base_url(
    env: dict[str, str],
    *,
    root: Path,
    port: int,
    base_environ: Mapping[str, str],
    env_file: Path | None = None,
) -> dict[str, str]:
    """Adjust scaffold-default ``SM_PUBLIC_BASE_URL`` for non-default dev ports."""
    from simple_module_core.settings.dotenv import _lookup_case_insensitive, parse_dotenv

    explicit_public_url = _lookup_case_insensitive(base_environ, "SM_PUBLIC_BASE_URL")
    if explicit_public_url is not None:
        env["SM_PUBLIC_BASE_URL"] = explicit_public_url
        return env
    if port != 8000:
        dotenv_path = env_file if env_file is not None else root / ".env"
        dotenv_val = _lookup_case_insensitive(parse_dotenv(dotenv_path), "SM_PUBLIC_BASE_URL")
        if dotenv_val is not None and dotenv_val.rstrip("/") == "http://localhost:8000":
            env["SM_PUBLIC_BASE_URL"] = f"http://localhost:{port}"
    return env


def exec_dev_api(*, chdir: str | None = None, argv: Sequence[str] = ()) -> int:
    """Launch ``uvicorn`` for ``make dev-api`` with consistent ``SM_PUBLIC_BASE_URL`` handling."""
    from simple_module_core.settings.dotenv import find_env_file

    args = list(argv)
    port = 8000
    for idx, item in enumerate(args):
        if item == "--port" and idx + 1 < len(args):
            port = int(args[idx + 1])
            break
        if item.startswith("--port="):
            port = int(item.split("=", 1)[1])
            break
    launch_dir = Path.cwd().resolve()
    child_env = os.environ.copy()
    explicit_root = child_env.get("SM_PROJECT_ROOT")
    if explicit_root:
        resolved_project_root = (launch_dir / explicit_root).resolve()
        if not Path(explicit_root).is_absolute():
            child_env["SM_PROJECT_ROOT"] = str(resolved_project_root)
        env_file = resolved_project_root / ".env"
    else:
        env_file = find_env_file()
    env = apply_dev_public_base_url(
        child_env,
        root=env_file.parent,
        port=port,
        base_environ=os.environ,
        env_file=env_file,
    )
    if chdir is not None:
        os.chdir(launch_dir / chdir)
    cmd = [sys.executable, "-m", "uvicorn", "main:app", "--reload", *args]
    if os.name == "nt":
        return subprocess.call(cmd, env=env)
    os.execvpe(sys.executable, cmd, env)
    return 0


def run_dev(root: Path, *, port: int = 8000, vite_port: int | None = None) -> int:
    from simple_module_core.settings.dotenv import load_dotenv_into_environ

    root = root.resolve()
    client = client_app_dir(root)
    base_environ = os.environ.copy()
    load_dotenv_into_environ(root / ".env")
    run_generation(root)
    check_port(port)
    selected = choose_vite_port(vite_port, api_port=port)
    env = apply_dev_public_base_url(
        {
            **os.environ,
            "SM_PROJECT_ROOT": str(root),
            "SM_DEV_SUPERVISED": "1",
            "SM_VITE_DEV_URL": f"http://localhost:{selected}",
        },
        root=root,
        port=port,
        base_environ=base_environ,
    )
    npm = shutil.which("npm")
    if npm is None:
        raise ValueError("npm not found on PATH; install Node.js first")
    workspace = client == root / "host/client_app"
    entry = "host.main:app" if workspace else "main:app"
    api = [
        sys.executable,
        "-m",
        "uvicorn",
        entry,
        "--reload",
        "--port",
        str(port),
        "--reload-dir",
        str(root),
        "--reload-include",
        "*locales/*.json",
    ]
    vite = [npm, "run", "dev", "--", "--host", "127.0.0.1", "--port", str(selected), "--strictPort"]
    typer.echo(f"API: http://localhost:{port}   Vite: {env['SM_VITE_DEV_URL']}")
    children: list[subprocess.Popen] = []
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

    shutdown = None

    def stop(signum, _frame):
        nonlocal shutdown
        shutdown = signum

    process_group = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )

    try:
        for sig in previous:
            signal.signal(sig, stop)
        for command, cwd in ((api, root), (vite, client)):
            if shutdown is not None:
                return 128 + shutdown
            children.append(subprocess.Popen(command, cwd=cwd, env=env, **process_group))
        while shutdown is None:
            for child in children:
                code = child.poll()
                if shutdown is not None:
                    return 128 + shutdown
                if code is not None:
                    return code if code >= 0 else 128 - code
            time.sleep(0.1)
        return 128 + shutdown
    finally:
        # A second Ctrl-C must not interrupt cleanup and leave the other group alive.
        for sig in previous:
            signal.signal(sig, signal.SIG_IGN)
        try:
            stop_children(children)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


def dev_command(
    port: Annotated[int, typer.Option(min=1, max=65535, help="API port.")] = 8000,
    vite_port: Annotated[
        int | None,
        typer.Option(min=1, max=65535, help="Vite port (default: first free from 5050)."),
    ] = None,
) -> None:
    """Generate frontend files, then supervise the API and Vite until either exits."""
    try:
        code = run_dev(resolve_project_root(), port=port, vite_port=vite_port)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from None
    raise typer.Exit(code)
