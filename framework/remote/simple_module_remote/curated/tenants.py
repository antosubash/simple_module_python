"""First-party curated commands for the ``tenants`` group."""

from __future__ import annotations

from typing import Any

import click

from simple_module_remote.curated._tenants_ops import (
    resolve_member_id,
    resolve_tenant,
    status_mutation,
    tenant_run_context,
)
from simple_module_remote.curated.provider import (
    DRY_RUN,
    CuratedContext,
    CuratedProvider,
    mutation_options,
    output_options,
    safe_segment,
)
from simple_module_remote.generate.emit import say

__all__ = ["TENANTS_REQUIRED_OPS", "tenants_provider"]

TENANTS_REQUIRED_OPS: tuple[str, ...] = (
    "tenants_list_tenants",
    "tenants_list_mine",
    "tenants_create_tenant",
    "tenants_list_members",
    "tenants_invite",
    "tenants_remove_member",
    "tenants_change_role",
    "tenants_suspend",
    "tenants_reactivate",
)


def _register_tenants(group: click.Group, cctx: CuratedContext) -> None:
    @group.command("list", help="List tenants.")
    @click.option("--search", default=None, help="Filter tenants by name or slug.")
    @click.option("--mine", is_flag=True, help="List only tenants the token belongs to.")
    @output_options
    @click.pass_context
    def list_tenants(ctx: click.Context, search: str | None, mine: bool, **kw: Any) -> None:
        run_ctx = cctx.run_context()
        if mine:
            data = cctx.call(ctx, "GET", "/api/tenants/")
        else:
            data = cctx.call(
                ctx, "GET", "/api/tenants/admin/", params={"q": search} if search else None
            )
        cctx.render(
            ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("show", help="Show a tenant by slug or id.")
    @click.argument("tenant")
    @output_options
    @click.pass_context
    def show_tenant(ctx: click.Context, tenant: str, **kw: Any) -> None:
        run_ctx = cctx.run_context()
        with cctx.open_client(run_ctx) as client:
            data = resolve_tenant(ctx, cctx, run_ctx, client, tenant)
        cctx.render(
            ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("create", help="Create a new tenant.")
    @click.argument("name")
    @click.option("--slug", default=None, help="URL slug for the tenant.")
    @mutation_options
    @output_options
    @click.pass_context
    def create_tenant(ctx: click.Context, name: str, slug: str | None, **kw: Any) -> None:
        body: dict[str, Any] = {"name": name}
        if slug is not None:
            body["slug"] = slug
        run_ctx = cctx.run_context()
        data = cctx.call(
            ctx, "POST", "/api/tenants/", json_body=body, yes=kw["yes"], dry_run=kw["dry_run"]
        )
        if data is not DRY_RUN:
            cctx.render(
                ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
            )

    @group.command("members", help="List members of a tenant (<slug|id>).")
    @click.argument("tenant")
    @click.option("--page", type=int, default=None, help="Page number.")
    @click.option("--per-page", type=int, default=None, help="Items per page.")
    @output_options
    @click.pass_context
    def list_members(ctx: click.Context, tenant: str, **kw: Any) -> None:
        params = {k: kw[k] for k in ("page", "per_page") if kw[k] is not None}
        run_ctx = tenant_run_context(cctx, tenant)
        with cctx.open_client(run_ctx) as client:
            data = cctx.send(
                ctx, run_ctx, client, "GET", "/api/tenants/current/members", params=params or None
            )
        cctx.render(
            ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("invite", help="Invite an email address to a tenant (<slug|id>).")
    @click.argument("tenant")
    @click.argument("email")
    @click.option("--role", default=None, help="Tenant role for the invited member.")
    @mutation_options
    @output_options
    @click.pass_context
    def invite_member(
        ctx: click.Context, tenant: str, email: str, role: str | None, **kw: Any
    ) -> None:
        body: dict[str, Any] = {"email": email}
        if role is not None:
            body["role"] = role
        path = "/api/tenants/current/invitations"
        run_ctx = tenant_run_context(cctx, tenant)
        if kw["dry_run"]:
            cctx.dry_run_line(run_ctx, "POST", path, json_body=body)
            return
        with cctx.open_client(run_ctx) as client:
            cctx.confirm(run_ctx, method="POST", path=path, yes=kw["yes"], mutation=True)
            cctx.banner(run_ctx)
            data = cctx.send(ctx, run_ctx, client, "POST", path, json_body=body)
        cctx.render(
            ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    @group.command("remove-member", help="Remove a member (<email|id>) from a tenant (<slug|id>).")
    @click.argument("tenant")
    @click.argument("member")
    @mutation_options
    @click.pass_context
    def remove_member(
        ctx: click.Context, tenant: str, member: str, yes: bool, dry_run: bool
    ) -> None:
        run_ctx = tenant_run_context(cctx, tenant)
        if dry_run:
            uid = member if "@" not in member else f"<id-for:{member}>"
            cctx.dry_run_line(run_ctx, "DELETE", f"/api/tenants/current/members/{uid}")
            return
        with cctx.open_client(run_ctx) as client:
            uid = safe_segment(resolve_member_id(ctx, cctx, run_ctx, client, member), "user id")
            path = f"/api/tenants/current/members/{uid}"
            cctx.confirm(run_ctx, method="DELETE", path=path, yes=yes, mutation=True)
            cctx.banner(run_ctx)
            cctx.send(ctx, run_ctx, client, "DELETE", path)
        say(run_ctx, "done (204 No Content)")

    @group.command("set-role", help="Change a member's role in a tenant (<slug|id>).")
    @click.argument("tenant")
    @click.argument("member")
    @click.argument("role")
    @mutation_options
    @output_options
    @click.pass_context
    def set_role(ctx: click.Context, tenant: str, member: str, role: str, **kw: Any) -> None:
        run_ctx = tenant_run_context(cctx, tenant)
        body = {"role": role}
        if kw["dry_run"]:
            uid = member if "@" not in member else f"<id-for:{member}>"
            cctx.dry_run_line(
                run_ctx, "PATCH", f"/api/tenants/current/members/{uid}", json_body=body
            )
            return
        with cctx.open_client(run_ctx) as client:
            uid = safe_segment(resolve_member_id(ctx, cctx, run_ctx, client, member), "user id")
            path = f"/api/tenants/current/members/{uid}"
            cctx.confirm(run_ctx, method="PATCH", path=path, yes=kw["yes"], mutation=True)
            cctx.banner(run_ctx)
            data = cctx.send(ctx, run_ctx, client, "PATCH", path, json_body=body)
        cctx.render(
            ctx, run_ctx, data, output=kw["output"], columns=kw["columns"], quiet=kw["quiet"]
        )

    for action, help_text in (
        ("suspend", "Suspend a tenant by slug or id."),
        ("reactivate", "Reactivate a suspended tenant by slug or id."),
    ):
        _add_status_cmd(group, cctx, action, help_text)


def _add_status_cmd(group: click.Group, cctx: CuratedContext, action: str, help_text: str) -> None:
    @group.command(action, help=help_text)
    @click.argument("tenant")
    @mutation_options
    @output_options
    @click.pass_context
    def _cmd(ctx: click.Context, tenant: str, **kw: Any) -> None:
        status_mutation(
            ctx,
            cctx,
            tenant,
            action,
            yes=kw["yes"],
            dry_run=kw["dry_run"],
            output=kw["output"],
            columns=kw["columns"],
            quiet=kw["quiet"],
        )


def tenants_provider() -> CuratedProvider:
    return CuratedProvider(
        name="tenants",
        tag="tenants",
        required_operations=TENANTS_REQUIRED_OPS,
        register=_register_tenants,
    )
