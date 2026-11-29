"""Stable identifiers for the api_tokens module."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from auth.contracts.tokens import PAT_PREFIX, SERVICE_KEY_PREFIX
from simple_module_core.access.permissions import PermissionCatalogue

MODULE_NAME: Final = "ApiTokens"
MODULE_PACKAGE: Final = "api_tokens"
LOCALE_NAMESPACE: Final = "api_tokens"

# Modules this one is ordered after: Auth owns the resolver chain (required);
# Users, when installed, owns the accounts a personal token acts for; Settings
# stores ``max_lifetime_days``.
MODULE_AUTH: Final = "Auth"
MODULE_USERS: Final = "Users"
MODULE_SETTINGS: Final = "Settings"


class TokenKind(StrEnum):
    PERSONAL = "personal"
    SERVICE = "service"


KIND_PREFIX: Final = {TokenKind.PERSONAL: PAT_PREFIX, TokenKind.SERVICE: SERVICE_KEY_PREFIX}

# Secret: 32 random bytes in base62, left-padded to a fixed width so a
# well-formed token can be recognised without touching the database.
SECRET_BYTES: Final = 32
SECRET_LENGTH: Final = 43  # ceil(256 / log2(62))
DISPLAY_PREFIX_LENGTH: Final = 8

# Prefix is load-bearing on SQLite, which has no per-module schemas.
TABLE_TOKEN: Final = "api_tokens_token"
IX_TOKEN_HASH: Final = "ix_api_tokens_token_hash_tenant"
TABLE_DEVICE_REQUEST: Final = "api_tokens_device_request"
IX_DEVICE_CODE_HASH: Final = "ix_api_tokens_device_request_device_code_hash"
IX_DEVICE_USER_CODE_HASH: Final = "ix_api_tokens_device_request_user_code_hash"
NAME_MAX_LENGTH: Final = 100
MAX_SCOPES: Final = 200


class DeviceRequestStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    CONSUMED = "consumed"


DEVICE_CODE_EXPIRES_SECONDS: Final = 600
DEVICE_POLL_INTERVAL_SECONDS: Final = 5
DEVICE_SLOW_DOWN_INCREMENT_SECONDS: Final = 5
DEVICE_MAX_FAILED_ATTEMPTS: Final = 5
DEVICE_DEFAULT_EXPIRY_DAYS: Final = 90
DEVICE_CLIENT_NAME_MAX: Final = 100
DEVICE_HOSTNAME_MAX: Final = 255
DEVICE_TENANT_HINT_MAX: Final = 100

# How stale ``last_used_at`` may get before a request rewrites it. Bounds
# the write load to one conditional UPDATE per token per window.
LAST_USED_WRITE_INTERVAL_SECONDS: Final = 300

PERM_GROUP: Final = "API tokens"


class Permissions(PermissionCatalogue, group=PERM_GROUP, label_key="api_tokens.permission_group"):
    USE = "api_tokens.use"
    MANAGE = "api_tokens.manage"


USER_ROLE: Final = "user"

# Roles a service key may never hold: ``admin`` would be the wildcard on a
# credential with no person behind it.
FORBIDDEN_SERVICE_ROLES: Final = frozenset({"admin"})

API_PREFIX: Final = "/api/api_tokens"
VIEW_PREFIX: Final = "/api-tokens"
ADMIN_VIEW_PREFIX: Final = "/admin/api-tokens"
# Trailing slash: both index routes are registered at "/" under their prefix.
USER_URL: Final = f"{VIEW_PREFIX}/"
ADMIN_URL: Final = f"{ADMIN_VIEW_PREFIX}/"
DEVICE_VIEW_URL: Final = f"{VIEW_PREFIX}/device"
DEVICE_START_API_PATH: Final = f"{API_PREFIX}/device/start"
DEVICE_TOKEN_API_PATH: Final = f"{API_PREFIX}/device/token"

PAGE_INDEX: Final = "ApiTokens/Index"
PAGE_ADMIN: Final = "ApiTokens/Admin"
PAGE_DEVICE_APPROVE: Final = "ApiTokens/DeviceApprove"

MENU_LABEL: Final = "API tokens"
MENU_LABEL_KEY: Final = "api_tokens.nav.api_tokens"
MENU_USER_ORDER: Final = 980
MENU_ADMIN_ORDER: Final = 130
MENU_ICON: Final = "key"

AUDIT_LINK_LABEL: Final = "API token"
AUDIT_LINK_LABEL_KEY: Final = "api_tokens.audit.token"
QP_TOKEN: Final = "token"

# Expiry presets offered by the pages, in days; the server accepts any whole
# number of days up to ``max_lifetime_days``.
EXPIRY_PRESETS_DAYS: Final = (7, 30, 90, 365)

# Durable handler names key undelivered outbox rows, so they keep the import
# path the handlers had before the module-layout move (renaming strands rows).
TENANT_CLEANUP_HANDLER: Final = "api_tokens.tenant_cleanup.purge_tenant_data"
USER_CLEANUP_HANDLER: Final = "api_tokens.user_cleanup.purge_user_tokens"
