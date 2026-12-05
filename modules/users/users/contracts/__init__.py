"""Public APIs for modules that depend on Users."""

from users.contracts.invalidation import SESSION_VERSION_CHANNEL
from users.contracts.provisioning import ensure_oauth_user
from users.demo.allowlist import (
    DemoWriteAllowlist,
    DemoWritePredicate,
    allow_demo_write,
    allow_demo_write_predicate,
)
from users.oauth.providers import OAuthProvider
from users.oauth.registry import OAuthProviderFactory, register_oauth_provider

__all__ = [
    "SESSION_VERSION_CHANNEL",
    "DemoWriteAllowlist",
    "DemoWritePredicate",
    "OAuthProvider",
    "OAuthProviderFactory",
    "allow_demo_write",
    "allow_demo_write_predicate",
    "ensure_oauth_user",
    "register_oauth_provider",
]
