"""First-party curated commands for the ``settings`` group."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click

from simple_module_remote.commands.runtime import CliError
from simple_module_remote.config.resolve import resolve_credential
from simple_module_remote.curated.provider import (
    DRY_RUN,
    CuratedContext,
    CuratedProvider,
    mutation_options,
    output_options,
    safe_segment,
)
from simple_module_remote.curated.settings_io import (
    SECRET_MASK,
    compute_diff,
    extract_export,
    find_module,
    load_import_file,
    parse_setting_key,
    validate_no_masks,
    write_export_0600,
)
from simple_module_remote.generate.emit import print_error, say
from simple_module_remote.http.errors import (
    EXIT_NOT_FOUND,
    ApiError,
    exit_code_for,
    is_success,
)

__all__ = ["SETTINGS_REQUIRED_OPS", "settings_provider"]

SETTINGS_REQUIRED_OPS: tuple[str, ...] = (
    "settings_list_modules",
    "settings_update_module",
    "settings_clear_module_field",
)


def _fetch_modules(
    ctx: click.Context, cctx: CuratedContext, run_ctx: Any, client: Any
) -> list[dict[str, Any]]:
    data = cctx.send(ctx, run_ctx, client, "GET", "/api/settings/modules")
    modules = data.get("modules") if isinstance(data, dict) else data
    if not isinstance(modules, list):
        raise CliError("unexpected response from /api/settings/modules")
    return [m for m in modules if isinstance(m, dict)]


def _fetch_modules_for_env(
    ctx: click.Context, cctx: CuratedContext, env_name: str
) -> list[dict[str, Any]]:
    config = cctx.state.config()
    env = config.envs.get(env_name)
    if env is None:
        known = ", ".join(sorted(config.envs)) or "none"
        raise CliError(f"unknown environment {env_name!r} (known: {known})")
    with cctx.state.guard():
        resolved = resolve_credential(
            cctx.state.store(),
            env,
            cctx.state.tenant(env),
            cctx.state.environ,
            cctx.state.cli,
            explicit=True,
        )
    run_ctx = cctx.state.run_context(env, explicit=True)
    with cctx.state.client(env, resolved.token) as client:
        run_ctx.redact = client.redact
        return _fetch_modules(ctx, cctx, run_ctx, client)


def _print_manual_list(run_ctx: Any, secrets: list[str], skipped_modules: list[str]) -> None:
    if not secrets and not skipped_modules:
        return
    say(run_ctx, "Set manually:")
    for key in sorted(set(secrets)):
        say(run_ctx, f"  secret: {key}")
    for pkg in sorted(set(skipped_modules)):
        say(run_ctx, f"  module (dedicated settings page): {pkg}")


def _register_settings(group: click.Group, cctx: CuratedContext) -> None:
    @group.command("list", help="List module settings (optionally filtered to one module).")
    @click.argument("module", required=False, default=None)
    @output_options
    @click.pass_context
    def list_settings(ctx: click.Context, module: str | None, **kw: Any) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            modules = _fetch_modules(ctx, cctx, run_ctx, client)
        selected = [find_module(modules, module)] if module else modules
        rows = [
            {
                "key": f"{mod.get('package', '')}.{f.get('name', '')}",
                "module": mod.get("package", ""),
                "field": f.get("name", ""),
                "value": SECRET_MASK if f.get("is_secret") else f.get("value"),
                "source": f.get("source"),
                "is_secret": bool(f.get("is_secret")),
            }
            for mod in selected
            for f in (mod.get("fields") or ())
            if isinstance(f, dict)
        ]
        cctx.render(
            ctx, run_ctx, rows, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("get", help="Get one module setting (<module.key>).")
    @click.argument("key")
    @output_options
    @click.pass_context
    def get_setting(ctx: click.Context, key: str, **kw: Any) -> None:
        pkg, fname = parse_setting_key(key)
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            modules = _fetch_modules(ctx, cctx, run_ctx, client)
        mod = find_module(modules, pkg)
        field = next(
            (
                f
                for f in (mod.get("fields") or ())
                if isinstance(f, dict) and f.get("name") == fname
            ),
            None,
        )
        if field is None:
            raise CliError(f"unknown setting {key!r}", code=EXIT_NOT_FOUND)
        row = {
            "key": f"{mod.get('package', pkg)}.{fname}",
            "module": mod.get("package", pkg),
            "field": fname,
            "value": SECRET_MASK if field.get("is_secret") else field.get("value"),
            "default": field.get("default"),
            "source": field.get("source"),
            "type": field.get("type"),
            "is_secret": bool(field.get("is_secret")),
        }
        cctx.render(
            ctx, run_ctx, row, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("set", help="Set one module setting (<module.key> <value>).")
    @click.argument("key")
    @click.argument("value")
    @click.option("--json", "as_json", is_flag=True, help="Parse VALUE as JSON.")
    @mutation_options
    @output_options
    @click.pass_context
    def set_setting(ctx: click.Context, key: str, value: str, as_json: bool, **kw: Any) -> None:
        pkg, fname = parse_setting_key(key)
        parsed: Any = value
        if as_json:
            try:
                parsed = json.loads(value)
            except ValueError as exc:
                raise click.UsageError(f"--json value is not valid JSON: {exc}") from None
        if isinstance(parsed, str) and parsed == SECRET_MASK:
            raise CliError(f"refusing to set masked secret value for {key}")
        path = f"/api/settings/modules/{safe_segment(pkg, 'module')}"
        run_ctx = cctx.run_context()
        data = cctx.call(
            ctx, "PUT", path, json_body={fname: parsed}, yes=kw["yes"], dry_run=kw["dry_run"]
        )
        if data is not DRY_RUN:
            cctx.render(
                ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
            )

    @group.command("unset", help="Clear a DB override for one module setting (<module.key>).")
    @click.argument("key")
    @mutation_options
    @click.pass_context
    def unset_setting(ctx: click.Context, key: str, yes: bool, dry_run: bool) -> None:
        pkg, fname = parse_setting_key(key)
        path = f"/api/settings/modules/{safe_segment(pkg, 'module')}/{safe_segment(fname, 'field')}"
        run_ctx = cctx.run_context()
        result = cctx.call(ctx, "DELETE", path, yes=yes, dry_run=dry_run)
        if result is not DRY_RUN:
            say(run_ctx, "done (204 No Content)")

    @group.command("export", help="Export non-secret module setting overrides as JSON.")
    @click.argument("module", required=False, default=None)
    @click.option("--out", "out_path", default=None, help="Write JSON to FILE with mode 0600.")
    @click.pass_context
    def export_settings(ctx: click.Context, module: str | None, out_path: str | None) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            modules = _fetch_modules(ctx, cctx, run_ctx, client)
        payload = extract_export(modules, module_filter=module)
        if out_path is not None:
            if not out_path:
                raise click.UsageError("--out needs a file name")
            write_export_0600(Path(out_path), payload)
            say(run_ctx, f"wrote {out_path} (mode 0600)")
            return
        if run_ctx.is_tty:
            say(
                run_ctx,
                "warning: exporting settings to a terminal; pass --out FILE to write a 0600 file",
            )
        run_ctx.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")

    @group.command("import", help="Import non-secret module settings from an export JSON file.")
    @click.argument("file")
    @mutation_options
    @click.pass_context
    def import_settings(ctx: click.Context, file: str, yes: bool, dry_run: bool) -> None:
        doc = load_import_file(file)
        to_import: dict[str, dict[str, Any]] = doc["modules"]
        validate_no_masks(to_import)

        run_ctx = cctx.run_context()
        manual_secrets = [s for s in (doc.get("skipped_secrets") or ()) if isinstance(s, str)]
        manual_modules = [m for m in (doc.get("skipped_modules") or ()) if isinstance(m, str)]

        with cctx.open_client(run_ctx) as client:
            server_modules = _fetch_modules(ctx, cctx, run_ctx, client)
            by_pkg = {str(m.get("package", "")): m for m in server_modules}
            work: list[tuple[str, dict[str, Any]]] = []
            for pkg, fields in sorted(to_import.items()):
                meta = by_pkg.get(pkg)
                if meta and meta.get("manage_url"):
                    say(run_ctx, f"skipping {pkg}: dedicated settings page ({meta['manage_url']})")
                    manual_modules.append(pkg)
                    continue
                if meta:
                    for f in meta.get("fields") or ():
                        if isinstance(f, dict) and f.get("is_secret") and f.get("name"):
                            manual_secrets.append(f"{pkg}.{f['name']}")
                if fields:
                    work.append((pkg, fields))

            if dry_run:
                for pkg, fields in work:
                    path = f"/api/settings/modules/{safe_segment(pkg, 'module')}"
                    cctx.dry_run_line(run_ctx, "PUT", path, json_body=fields)
                _print_manual_list(run_ctx, manual_secrets, manual_modules)
                return

            if work:
                cctx.confirm(
                    run_ctx, method="PUT", path="/api/settings/modules", yes=yes, mutation=True
                )
                cctx.banner(run_ctx)

            applied: list[str] = []
            for pkg, fields in work:
                path = f"/api/settings/modules/{safe_segment(pkg, 'module')}"
                try:
                    resp = client.request("PUT", path, json=fields)
                except ApiError as exc:
                    say(run_ctx, f"applied before failure: {', '.join(applied) or 'none'}")
                    say(run_ctx, f"error: {pkg}: {exc.message}")
                    ctx.exit(exit_code_for(exc.status))
                if not is_success(resp.status_code):
                    say(run_ctx, f"applied before failure: {', '.join(applied) or 'none'}")
                    print_error(run_ctx, resp)
                    ctx.exit(exit_code_for(resp.status_code))
                applied.append(pkg)

        say(run_ctx, f"applied: {', '.join(applied) or 'none'}")
        _print_manual_list(run_ctx, manual_secrets, manual_modules)

    @group.command("diff", help="Compare non-secret setting overrides between two environments.")
    @click.option("--from", "from_env", required=True, help="Source environment name.")
    @click.option("--to", "to_env", required=True, help="Target environment name.")
    @click.argument("module", required=False, default=None)
    @output_options
    @click.pass_context
    def diff_settings(
        ctx: click.Context, from_env: str, to_env: str, module: str | None, **kw: Any
    ) -> None:
        left_mods = _fetch_modules_for_env(ctx, cctx, from_env)
        right_mods = _fetch_modules_for_env(ctx, cctx, to_env)
        left = extract_export(left_mods, module_filter=module)["modules"]
        right = extract_export(right_mods, module_filter=module)["modules"]
        rows = compute_diff(left, right)
        run_ctx = cctx.state.run_context(cctx.state.config().envs[from_env], explicit=True)
        cctx.render(
            ctx, run_ctx, rows, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )


def settings_provider() -> CuratedProvider:
    return CuratedProvider(
        name="settings",
        tag="settings",
        required_operations=SETTINGS_REQUIRED_OPS,
        register=_register_settings,
    )
