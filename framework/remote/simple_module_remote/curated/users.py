"""First-party curated commands for the ``users`` group."""

from __future__ import annotations

import csv
import io
import sys
import uuid
from pathlib import Path
from typing import Any

import click

from simple_module_remote.commands.runtime import CliError
from simple_module_remote.curated.provider import (
    DRY_RUN,
    CuratedContext,
    CuratedProvider,
    mutation_options,
    output_options,
    safe_segment,
)
from simple_module_remote.generate.emit import say
from simple_module_remote.http.errors import EXIT_NOT_FOUND
from simple_module_remote.output.reasons import os_reason

__all__ = ["USERS_REQUIRED_OPS", "users_provider"]

USERS_REQUIRED_OPS: tuple[str, ...] = (
    "users_admin_list_users",
    "users_admin_get_user",
    "users_admin_invite_user",
    "users_admin_bulk_invite",
    "users_admin_disable_user",
    "users_admin_enable_user",
    "users_admin_unlock_user",
    "users_admin_set_roles",
    "users_admin_reset_password_link",
    "users_admin_list_linked_sign_ins",
    "users_admin_unlink_sign_in_api",
)

_SIMPLE_ACTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("disable", "PATCH", "/disable", "Disable a user account by email or id."),
    ("enable", "PATCH", "/enable", "Re-enable a disabled user account by email or id."),
    ("unlock", "PATCH", "/unlock", "Unlock a locked-out user account by email or id."),
    ("reset-link", "POST", "/reset-password-link", "Generate a password-reset link for a user."),
)


def _as_uuid(ref: str) -> str | None:
    try:
        return str(uuid.UUID(ref))
    except ValueError:
        return None


def _resolve_user_id(
    click_ctx: click.Context, cctx: CuratedContext, run_ctx: Any, client: Any, ref: str
) -> str:
    parsed = _as_uuid(ref)
    if parsed is not None:
        return parsed
    rows = cctx.send(
        click_ctx, run_ctx, client, "GET", "/api/users/admin", params={"q": ref, "per_page": 100}
    )
    items = (
        rows if isinstance(rows, list) else (rows.get("items") if isinstance(rows, dict) else [])
    )
    target = ref.lower()
    matches = [
        u for u in items if isinstance(u, dict) and str(u.get("email") or "").lower() == target
    ]
    if not matches:
        raise CliError(f"no user found matching {ref!r}", code=EXIT_NOT_FOUND)
    if len(matches) > 1:
        raise CliError(f"ambiguous user {ref!r}: {len(matches)} matches; pass a user id")
    return str(matches[0]["id"])


def _read_bulk_emails(source: str) -> list[str]:
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CliError(f"cannot read {source}: {os_reason(exc)}") from None
    rows = [r for r in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in r)]
    if not rows:
        raise CliError(f"no email addresses found in {source}")
    header = [cell.strip().lower() for cell in rows[0]]
    if "email" in header:
        idx = header.index("email")
        emails = [r[idx].strip() for r in rows[1:] if len(r) > idx and r[idx].strip()]
    else:
        emails = [r[0].strip() for r in rows if r[0].strip() and not r[0].strip().startswith("#")]
    if not emails:
        raise CliError(f"no email addresses found in {source}")
    return emails


def _user_mutation(
    click_ctx: click.Context,
    cctx: CuratedContext,
    user_ref: str,
    method: str,
    suffix: str,
    *,
    json_body: Any = None,
    yes: bool,
    dry_run: bool,
    kw: dict[str, Any] | None = None,
) -> None:
    run_ctx = cctx.run_context()
    if dry_run:
        uid = _as_uuid(user_ref) or f"<id-for:{user_ref}>"
        cctx.dry_run_line(run_ctx, method, f"/api/users/admin/{uid}{suffix}", json_body=json_body)
        return
    with cctx.open_client(run_ctx) as client:
        uid = safe_segment(_resolve_user_id(click_ctx, cctx, run_ctx, client, user_ref), "user id")
        path = f"/api/users/admin/{uid}{suffix}"
        cctx.confirm(run_ctx, method=method, path=path, yes=yes, mutation=True)
        cctx.banner(run_ctx)
        data = cctx.send(click_ctx, run_ctx, client, method, path, json_body=json_body)
    if data is None:
        say(run_ctx, "done (204 No Content)")
    else:
        _render_kw(click_ctx, cctx, run_ctx, data, kw or {})


def _render_kw(
    ctx: click.Context, cctx: CuratedContext, run_ctx: Any, data: Any, kw: dict[str, Any]
) -> None:
    cctx.render(
        ctx,
        run_ctx,
        data,
        output=kw.get("output"),
        columns=kw.get("columns"),
        quiet=bool(kw.get("quiet")),
    )


def _add_simple_action(
    group: click.Group, cctx: CuratedContext, name: str, method: str, suffix: str, help_text: str
) -> None:
    @group.command(name, help=help_text)
    @click.argument("user")
    @mutation_options
    @output_options
    @click.pass_context
    def _cmd(ctx: click.Context, user: str, **kw: Any) -> None:
        _user_mutation(ctx, cctx, user, method, suffix, yes=kw["yes"], dry_run=kw["dry_run"], kw=kw)


def _register_users(group: click.Group, cctx: CuratedContext) -> None:
    @group.command("list", help="List users with optional search and role filters.")
    @click.option("--search", default=None, help="Search by email or full name.")
    @click.option("--role", default=None, help="Filter by role name.")
    @click.option("--status", default=None, help="Filter by user status.")
    @click.option("--page", type=int, default=None, help="Page number.")
    @click.option("--per-page", type=int, default=None, help="Items per page.")
    @output_options
    @click.pass_context
    def list_users(ctx: click.Context, **kw: Any) -> None:
        params = {
            api_k: kw[opt]
            for api_k, opt in (
                ("q", "search"),
                ("role", "role"),
                ("status", "status"),
                ("page", "page"),
                ("per_page", "per_page"),
            )
            if kw[opt] is not None
        }
        run_ctx = cctx.run_context()
        data = cctx.call(ctx, "GET", "/api/users/admin", params=params or None)
        _render_kw(ctx, cctx, run_ctx, data, kw)

    @group.command("show", help="Show a user by email or id.")
    @click.argument("user")
    @output_options
    @click.pass_context
    def show_user(ctx: click.Context, user: str, **kw: Any) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            uid = safe_segment(_resolve_user_id(ctx, cctx, run_ctx, client, user), "user id")
            data = cctx.send(ctx, run_ctx, client, "GET", f"/api/users/admin/{uid}")
        _render_kw(ctx, cctx, run_ctx, data, kw)

    @group.command("invite", help="Invite a user by email.")
    @click.argument("email")
    @click.option("--role", "roles", multiple=True, help="Role to assign (repeatable).")
    @click.option("--name", "full_name", default=None, help="Full name of the user.")
    @mutation_options
    @output_options
    @click.pass_context
    def invite_user(ctx: click.Context, email: str, **kw: Any) -> None:
        body: dict[str, Any] = {"email": email}
        if kw["full_name"] is not None:
            body["full_name"] = kw["full_name"]
        if kw["roles"]:
            body["role_names"] = list(kw["roles"])
        run_ctx = cctx.run_context()
        data = cctx.call(
            ctx,
            "POST",
            "/api/users/admin/invite",
            json_body=body,
            yes=kw["yes"],
            dry_run=kw["dry_run"],
        )
        if data is not DRY_RUN:
            _render_kw(ctx, cctx, run_ctx, data, kw)

    @group.command("invite-bulk", help="Bulk-invite users from a CSV file (or '-' for stdin).")
    @click.argument("csv_file")
    @click.option("--role", "roles", multiple=True, help="Role to assign to all invited users.")
    @click.option("--message", default=None, help="Optional invitation message.")
    @mutation_options
    @output_options
    @click.pass_context
    def invite_bulk(ctx: click.Context, csv_file: str, **kw: Any) -> None:
        body: dict[str, Any] = {"emails": _read_bulk_emails(csv_file)}
        if kw["roles"]:
            body["role_names"] = list(kw["roles"])
        if kw["message"] is not None:
            body["message"] = kw["message"]
        run_ctx = cctx.run_context()
        data = cctx.call(
            ctx,
            "POST",
            "/api/users/admin/invite/bulk",
            json_body=body,
            yes=kw["yes"],
            dry_run=kw["dry_run"],
        )
        if data is not DRY_RUN:
            _render_kw(ctx, cctx, run_ctx, data, kw)

    for action in _SIMPLE_ACTIONS:
        _add_simple_action(group, cctx, *action)

    @group.command("set-roles", help="Replace a user's assigned roles.")
    @click.argument("user")
    @click.argument("roles", nargs=-1, required=True)
    @mutation_options
    @output_options
    @click.pass_context
    def set_roles(ctx: click.Context, user: str, roles: tuple[str, ...], **kw: Any) -> None:
        _user_mutation(
            ctx,
            cctx,
            user,
            "PUT",
            "/roles",
            json_body={"role_names": list(roles)},
            yes=kw["yes"],
            dry_run=kw["dry_run"],
            kw=kw,
        )

    @group.command("sign-ins", help="List external sign-ins linked to a user.")
    @click.argument("user")
    @output_options
    @click.pass_context
    def sign_ins(
        ctx: click.Context, user: str, output: str | None, columns: str | None, quiet: bool
    ) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            uid = safe_segment(_resolve_user_id(ctx, cctx, run_ctx, client, user), "user id")
            data = cctx.send(ctx, run_ctx, client, "GET", f"/api/users/admin/{uid}/linked-sign-ins")
        rows = data.get("linked_sign_ins", data) if isinstance(data, dict) else data
        cctx.render(ctx, run_ctx, rows, output=output, columns=columns, quiet=quiet)

    @group.command("unlink-sign-in", help="Unlink an external sign-in from a user.")
    @click.argument("user")
    @click.argument("link_id")
    @mutation_options
    @click.pass_context
    def unlink_sign_in(
        ctx: click.Context, user: str, link_id: str, yes: bool, dry_run: bool
    ) -> None:
        safe_link = safe_segment(link_id, "link id")
        _user_mutation(
            ctx, cctx, user, "DELETE", f"/linked-sign-ins/{safe_link}", yes=yes, dry_run=dry_run
        )


def users_provider() -> CuratedProvider:
    return CuratedProvider(
        name="users",
        tag="users",
        required_operations=USERS_REQUIRED_OPS,
        register=_register_users,
    )
