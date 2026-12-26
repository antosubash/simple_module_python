"""Routes, page names, cookie names and session keys."""

_MODULE_AUTH = "Auth"
_MODULE_SETTINGS = "Settings"
PROVIDER_NAME = "next_identity"
_PAGE_LOGIN = "NextIdentity/Login"
_PAGE_LOGGED_OUT = "NextIdentity/LoggedOut"

LOGIN_PATH = "/next-identity/login"
LOGOUT_PATH = "/next-identity/logout"
LOGGED_OUT_PATH = "/next-identity/logged-out"

# Where the SDK's own routes live. ``/auth`` (its default) is the Auth module's prefix.
SDK_BASE_PATH = "/api/next_identity/auth"
AUTH_LOGIN_PATH = f"{SDK_BASE_PATH}/login"
AUTH_CALLBACK_PATH = f"{SDK_BASE_PATH}/callback"
AUTH_BACKCHANNEL_LOGOUT_PATH = f"{SDK_BASE_PATH}/backchannel-logout"
SDK_LOGOUT_PATH = f"{SDK_BASE_PATH}/logout"

# The auth server calls this for every signed-out user from one address, so the
# public per-IP budget would drop sign-outs in a burst.
BACKCHANNEL_LOGOUT_RATE = "1200/minute"

COOKIE_PREFIX = "next_identity"
COOKIE_KEY_INFO = b"next-identity-cookies"

ROLE_ADMIN = "admin"
ROLE_USER = "user"

# Framework session: which identity it was opened for, and the refresh cooldown.
SESSION_BINDING_KEY = "next_identity_user"
SESSION_REFRESH_RETRY_AT_KEY = "next_identity_refresh_retry_at"

# ``scope["state"]`` slot for Set-Cookie headers the response must carry.
PENDING_COOKIES_KEY = "next_identity_set_cookies"
