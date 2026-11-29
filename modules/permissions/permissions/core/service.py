"""PermissionService — reads the in-memory registry and persists role/user maps."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request
from simple_module_core.access.role_directory import (
    NullRoleDirectory,
    RoleDirectory,
    get_role_directory,
)
from simple_module_core.access.user_directory import DirectoryUser, NullUserDirectory, UserDirectory
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from permissions.contracts.schemas import (
    PermissionGroupOut,
    RoleOut,
    RolePermissionsOut,
    UserOut,
    UserPermissionsOut,
)
from permissions.core._registry_sync import RegistrySyncMixin, _role_names
from permissions.core.group_labels import localized_groups
from permissions.core.write_safety import check_permission_write
from permissions.models import RolePermission, UserPermission

if TYPE_CHECKING:
    from simple_module_core.access.permissions import PermissionRegistry


def _user_out(user: DirectoryUser) -> UserOut:
    return UserOut(id=uuid.UUID(user.id), email=user.email or "", full_name=user.full_name)


class PermissionService(RegistrySyncMixin):
    """Bridges the in-memory :class:`PermissionRegistry` and the DB.

    The registry is the source of truth for *which* permission keys exist
    (auto-discovered at boot from each module's ``register_permissions``
    hook). The DB stores the mutable mapping of those keys onto:

    * roles — applied to every user holding that role
    * users — granted directly on top of (or independent of) roles, read
      through the app's user directory; role names come from its role directory.
    """

    def __init__(
        self,
        db: AsyncSession,
        registry: PermissionRegistry,
        directory: UserDirectory | None = None,
        app: FastAPI | None = None,
        *,
        request: Request | None = None,
        role_directory: RoleDirectory | None = None,
    ) -> None:
        self.app = app
        self.request = request
        self.db = db
        self.registry = registry
        self.directory: UserDirectory = directory or NullUserDirectory()
        self.role_directory = role_directory or (
            get_role_directory(app)
            if app is not None
            else directory
            if isinstance(directory, RoleDirectory)
            else NullRoleDirectory()
        )

    # ── Registry read-outs ─────────────────────────────────────

    def list_registered_groups(
        self, translate: Callable[[str], str] | None = None
    ) -> list[PermissionGroupOut]:
        return localized_groups(self.registry, translate)

    def _registered_keys(self) -> set[str]:
        return set(self.registry.all_permissions)

    # ── Role helpers ───────────────────────────────────────────

    async def _load_roles(self) -> list[RoleOut]:
        return [
            RoleOut(
                id=r.id or uuid.uuid5(uuid.NAMESPACE_URL, f"simple-module:role:{r.name}"),
                name=r.name,
                label=r.label,
                description=r.description,
            )
            for r in await self.role_directory.list_roles(self.db)
        ]

    async def list_roles_with_counts(self) -> list[tuple[RoleOut, int]]:
        roles = await self._load_roles()
        counts_result = await self.db.execute(
            select(RolePermission.role_name, func.count()).group_by(RolePermission.role_name)
        )
        counts = dict(counts_result.all())
        return [(r, counts.get(r.name, 0)) for r in roles]

    async def get_role(self, role_id: uuid.UUID) -> RoleOut | None:
        return next((r for r in await self._load_roles() if r.id == role_id), None)

    async def get_role_permissions(self, role_id: uuid.UUID) -> RolePermissionsOut | None:
        role = await self.get_role(role_id)
        if role is None:
            return None
        keys = await self._get_role_keys(role.name)
        return RolePermissionsOut(role=role, permissions=sorted(keys))

    async def _get_role_keys(self, role_name: str) -> list[str]:
        result = await self.db.execute(
            select(RolePermission.permission_key).where(RolePermission.role_name == role_name)
        )
        return list(result.scalars().all())

    async def set_role_permissions(
        self,
        role_id: uuid.UUID,
        keys: list[str],
        assigned_by: str | None = None,
    ) -> RolePermissionsOut | None:
        role = await self.get_role(role_id)
        if role is None:
            return None

        registered = self._registered_keys()
        wanted = {k for k in keys if k in registered}
        existing = set(await self._get_role_keys(role.name))
        await check_permission_write(
            self.request,
            self.registry,
            wanted - existing,
            role=(role.name, self._resolve_role_permissions([role.name]) | existing),
        )
        to_remove = (existing - wanted) & registered  # unregistered grants are never pruned

        if to_remove:
            await self.db.execute(
                delete(RolePermission).where(
                    col(RolePermission.role_name) == role.name,
                    RolePermission.permission_key.in_(to_remove),
                )
            )
        self.db.add_all(
            RolePermission(role_name=role.name, permission_key=key, assigned_by=assigned_by)
            for key in wanted - existing
        )
        await self.db.flush()

        # Replace only the DB overlay: code-registered mappings stay in effect, removed
        # DB keys drop without a restart, and unregistered stored grants stay mapped.
        async def committed() -> None:
            if self.app is None:
                self.registry.set_role_overlay(role.name, wanted | (existing - registered))
            else:
                from permissions.grants.role_invalidation import CHANNEL

                await self.app.state.sm.invalidation.publish(CHANNEL, key=role.name)

        self.db.on_commit(committed)

        return RolePermissionsOut(role=role, permissions=sorted(wanted))

    # ── User helpers ───────────────────────────────────────────

    async def _get_user(self, user_id: uuid.UUID) -> DirectoryUser | None:
        found = await self.directory.get_many(self.db, [str(user_id)])
        user = found.get(str(user_id))
        if user is None:
            return None
        return replace(user, roles=await self.role_directory.user_roles(self.db, str(user_id)))

    async def get_user_direct_keys(self, user_id: uuid.UUID) -> list[str]:
        """Keys granted directly to *user_id* (roles excluded)."""
        result = await self.db.execute(
            select(UserPermission.permission_key).where(UserPermission.user_id == user_id)
        )
        return list(result.scalars().all())

    async def list_users_with_counts(
        self, *, limit: int = 50, search: str | None = None
    ) -> list[tuple[UserOut, int]]:
        """Users who have at least one direct grant, plus an optional search."""
        users = [_user_out(u) for u in await self.directory.search(self.db, search, limit=limit)]
        if not users:
            return []

        user_ids = [u.id for u in users]
        counts_result = await self.db.execute(
            select(UserPermission.user_id, func.count())
            .where(UserPermission.user_id.in_(user_ids))
            .group_by(UserPermission.user_id)
        )
        counts = dict(counts_result.all())
        return [(u, counts.get(u.id, 0)) for u in users]

    async def get_user_permissions(self, user_id: uuid.UUID) -> UserPermissionsOut | None:
        user = await self._get_user(user_id)
        if user is None:
            return None
        direct = set(await self.get_user_direct_keys(user_id))
        role_names = _role_names(user)
        inherited = self._resolve_role_permissions(role_names) - direct
        return UserPermissionsOut(
            user=_user_out(user),
            roles=sorted(role_names),
            roles_known=user.roles is not None,
            direct=sorted(direct),
            inherited=sorted(inherited),
            inherited_by=self._resolve_role_sources(role_names),
        )

    async def set_user_permissions(
        self,
        user_id: uuid.UUID,
        keys: list[str],
        assigned_by: str | None = None,
    ) -> UserPermissionsOut | None:
        user = await self._get_user(user_id)
        if user is None:
            return None

        registered = self._registered_keys()
        wanted = {k for k in keys if k in registered}
        existing = set(await self.get_user_direct_keys(user_id))
        await check_permission_write(self.request, self.registry, wanted - existing, user)
        to_remove = (existing - wanted) & registered

        if to_remove:
            await self.db.execute(
                delete(UserPermission).where(
                    col(UserPermission.user_id) == user_id,
                    UserPermission.permission_key.in_(to_remove),
                )
            )
        self.db.add_all(
            UserPermission(user_id=user_id, permission_key=key, assigned_by=assigned_by)
            for key in wanted - existing
        )
        await self.db.flush()

        from permissions.grants.source import clear_grants_cache, publish_grants_changed

        app = self.app
        if app is None:
            self.db.on_commit(clear_grants_cache)
        else:
            self.db.on_commit(lambda: publish_grants_changed(app, user_id))

        role_names = _role_names(user)
        inherited = self._resolve_role_permissions(role_names) - wanted
        return UserPermissionsOut(
            user=_user_out(user),
            roles=sorted(role_names),
            roles_known=user.roles is not None,
            direct=sorted(wanted),
            inherited=sorted(inherited),
            inherited_by=self._resolve_role_sources(role_names),
        )
