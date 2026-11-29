"""Resolution and credential helpers for curated ``tenants`` commands."""

from __future__ import annotations

import uuid
from typing import Any

import click

from simple_module_remote.commands.runtime import CliError, fetch_whoami
from simple_module_remote.config.credentials import (
    describe_tenant,
    is_single_tenant,
    tenant_matches,
    token_env_var,
)
from simple_module_remote.config.resolve import resolve_credential
from simple_module_remote.curated.provider import CuratedContext, safe_segment
from simple_module_remote.generate.context import RunContext
from simple_module_remote.http.errors import EXIT_NOT_FOUND, ApiError, exit_code_for

__all__ = [
    "as_uuid",
    "resolve_member_id",
    "resolve_tenant",
    "status_mutation",
    "tenant_run_context",
]


def as_uuid(ref: str) -> str | None:
    """Return ``ref`` unchanged if it parses as a UUID (preserving hex-without-hyphens ids)."""
    try:
        uuid.UUID(ref)
        return ref
    except ValueError:
        return None


def tenant_run_context(cctx: CuratedContext, tenant_ref: str) -> RunContext:
    """Build a RunContext targeting ``tenant_ref`` (slot or matching plain login)."""
    env, explicit = cctx.select()
    run_ctx = cctx.state.run_context(env, explicit)
    var = token_env_var(cctx.state.cli)
    if cctx.state.environ.get(var) and explicit:

        def make_env_client():
            with cctx.state.guard():
                resolved = resolve_credential(
                    cctx.state.store(), env, tenant_ref, cctx.state.environ, cctx.state.cli, True
                )
            client = cctx.state.client(env, resolved.token)
            try:
                who = fetch_whoami(client)
            except ApiError as exc:
                client.close()
                raise CliError(
                    f"cannot verify token tenant: {exc.message}", exit_code_for(exc.status)
                ) from None
            if not is_single_tenant(who) and not tenant_matches(tenant_ref, who):
                client.close()
                pinned = describe_tenant(who.get("tenant_slug"), who.get("tenant_id"))
                raise CliError(f"token from {var} is pinned to tenant {pinned}, not {tenant_ref!r}")
            run_ctx.tenant = who.get("tenant_slug") or tenant_ref
            return client

        run_ctx.client_factory = make_env_client
        run_ctx.tenant = tenant_ref
        return run_ctx

    store = cctx.state.store()
    slot_tenant: str | None = tenant_ref
    if store.get(f"{env.name}/{tenant_ref}") is None:
        plain = store.get(env.name)
        if plain is not None and tenant_matches(tenant_ref, plain.pins()):
            slot_tenant = None

    def make_client():
        with cctx.state.guard():
            resolved = resolve_credential(
                store, env, slot_tenant, cctx.state.environ, cctx.state.cli, explicit
            )
        client = cctx.state.client(env, resolved.token)
        run_ctx.tenant = resolved.tenant_label or tenant_ref
        return client

    run_ctx.client_factory = make_client
    run_ctx.tenant = tenant_ref
    return run_ctx


def resolve_tenant(
    ctx: click.Context, cctx: CuratedContext, run_ctx: RunContext, client: Any, ref: str
) -> dict[str, Any]:
    rows = cctx.send(ctx, run_ctx, client, "GET", "/api/tenants/admin/")
    items = rows if isinstance(rows, list) else []
    lowered = ref.lower()
    matches = [
        t
        for t in items
        if isinstance(t, dict)
        and (str(t.get("id", "")) == ref or str(t.get("slug") or "").lower() == lowered)
    ]
    if not matches:
        raise CliError(f"no tenant found matching {ref!r}", code=EXIT_NOT_FOUND)
    if len(matches) > 1:
        raise CliError(f"ambiguous tenant {ref!r}: {len(matches)} matches; pass a tenant id")
    return matches[0]


def resolve_member_id(
    ctx: click.Context, cctx: CuratedContext, run_ctx: RunContext, client: Any, member_ref: str
) -> str:
    if "@" not in member_ref:
        return member_ref
    target = member_ref.lower()
    page = 1
    while True:
        data = cctx.send(
            ctx,
            run_ctx,
            client,
            "GET",
            "/api/tenants/current/members",
            params={"page": page, "per_page": 100},
        )
        items = (
            data.get("items")
            if isinstance(data, dict)
            else (data if isinstance(data, list) else [])
        )
        matches = [
            m for m in items if isinstance(m, dict) and str(m.get("email") or "").lower() == target
        ]
        if len(matches) > 1:
            raise CliError(f"ambiguous member {member_ref!r}; pass a user id")
        if matches:
            return str(matches[0]["user_id"])
        pages = int(data.get("pages", 1)) if isinstance(data, dict) else 1
        if page >= pages:
            break
        page += 1
    raise CliError(f"no member found matching {member_ref!r}", code=EXIT_NOT_FOUND)


def status_mutation(
    ctx: click.Context,
    cctx: CuratedContext,
    tenant_ref: str,
    action: str,
    *,
    yes: bool,
    dry_run: bool,
    output: str | None,
    columns: str | None,
    quiet: bool,
) -> None:
    run_ctx = cctx.run_context()
    if dry_run:
        tid = as_uuid(tenant_ref) or f"<id-for:{tenant_ref}>"
        cctx.dry_run_line(run_ctx, "POST", f"/api/tenants/admin/{tid}/{action}")
        return
    with cctx.open_client(run_ctx) as client:
        tid = as_uuid(tenant_ref) or str(
            resolve_tenant(ctx, cctx, run_ctx, client, tenant_ref)["id"]
        )
        path = f"/api/tenants/admin/{safe_segment(tid, 'tenant id')}/{action}"
        cctx.confirm(run_ctx, method="POST", path=path, yes=yes, mutation=True)
        cctx.banner(run_ctx)
        data = cctx.send(ctx, run_ctx, client, "POST", path)
    cctx.render(ctx, run_ctx, data, output=output, columns=columns, quiet=quiet)
