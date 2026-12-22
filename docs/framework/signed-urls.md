# Signed URLs

Signed URLs authenticate a specific path, HTTP method, query string, purpose,
and optional tenant using HMAC-SHA256 derived from the application root secret
via `derive_key(root_secret, b"simple-module/v1/core/signed-url")` in
`framework/core/simple_module_core/runtime/crypto.py`.

Use them for capability links such as temporary file downloads, email
unsubscribe/action links, or expiring export URLs without creating a session.

> **Multi-use capability caveat:** Pure HMAC signed URLs are **multi-use bearer
> capabilities** until `expires`. Anyone who obtains the URL can replay it any
> number of times before it expires. If an action must be **single-use** or
> individually revocable (password resets, email verification, invitations,
> one-time confirmations), store a nonce or token hash in the database and mark
> it consumed on first use.

## Core signing and verification

The low-level primitive lives in
`framework/core/simple_module_core/runtime/signed_urls.py`:

```python
from datetime import timedelta

from simple_module_core.runtime.signed_urls import (
    SignedUrlError,
    sign_temporary_url,
    verify_signed_url,
)

url = sign_temporary_url(
    "https://app.example.com/api/exports/42?format=csv",
    secret=root_secret,
    purpose="exports.download",
    expires_in=timedelta(minutes=15),
    tenant_id="tenant-1",
)

try:
    verified = verify_signed_url(
        url,
        secrets=[current_secret, previous_secret],
        purpose="exports.download",
        tenant_id="tenant-1",
    )
except SignedUrlError as exc:
    # exc.code is a SignedUrlErrorCode: missing_signature, invalid_signature,
    # missing_expires, invalid_expires, or expired.
    ...
```

Key properties:

- **Mandatory `purpose`:** Every signature binds a non-blank `purpose` domain
  separator so a link minted for `exports.download` cannot be replayed against
  another endpoint.
- **Canonical input:** Signing covers `purpose`, uppercase HTTP `method`
  (default `"GET"`), the single-decoded routing path (preserving segment
  boundaries without collapsing repeated slashes or dot segments), optional
  `tenant_id`, and all query pairs excluding `signature` sorted stably by key
  (reordering distinct keys preserves validity while reordering repeated values
  for the same key invalidates it). Appending any unsigned query parameter
  (even with an empty value) or modifying any parameter invalidates the
  signature; both `signature` and `expires` are reserved query parameter names.
- **Expiration & TTL cap:** `sign_temporary_url` attaches an integer Unix
  `expires` query parameter (which is itself signed) and enforces `max_ttl`
  (default 30 days) against the encoded expiration timestamp.
  `verify_signed_url` evaluates `expires` via `utcnow()` and rejects permanent
  URLs unless `allow_permanent=True`.
- **Key rotation:** Pass `secrets=[current_secret, *previous_secrets]` to
  `verify_signed_url`, or configure `SM_PREVIOUS_SECRET_KEYS`
  (`BootstrapSettings.previous_secret_keys`) on the host for verification-only
  fallback keys while minting always uses `secret_key`. Signatures are compared
  in constant time with `hmac.compare_digest`.
- **Signature parameter name:** The query parameter is always `signature`,
  which `framework/hosting/simple_module_hosting/observability/sentry_scrub_text.py`
  already redacts in Sentry payloads, and `RequestLoggingMiddleware` logs only
  the request path (never query strings). In production, disable ASGI server
  access logs (`--no-access-log`) or redact query strings at your reverse proxy
  so replayable URLs are not written to proxy or Uvicorn access logs.

## Protecting FastAPI routes

Use `RequiresSignedUrl` from
`framework/hosting/simple_module_hosting/auth/signed_urls.py` together with
`register_public_routes` when anonymous recipients should reach the endpoint:

```python
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from simple_module_core.runtime.signed_urls import SignedUrlVerification
from simple_module_core.web.public_routes import PublicRouteRegistry
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.signed_urls import (
    RequiresSignedUrl,
    build_temporary_signed_url,
)

router = APIRouter(prefix="/api/exports")


def register_public_routes(registry: PublicRouteRegistry) -> None:
    # Allow anonymous recipients to hit the GET download route; keep POST minting private.
    registry.add_prefix("/api/exports/download/", methods={"GET"})


@router.get("/download/{export_id}")
async def download_export(
    export_id: str,
    verified: SignedUrlVerification = Depends(
        RequiresSignedUrl("exports.download", methods=("GET",), bind_tenant=True)
    ),
) -> dict[str, str | None]:
    return {"export_id": export_id, "tenant_id": verified.tenant_id}


@router.post(
    "/links/{export_id}",
    dependencies=[Depends(RequiresPermission("exports.read"))],
)
async def create_download_link(export_id: str, request: Request) -> dict[str, str]:
    url = build_temporary_signed_url(
        f"/api/exports/download/{export_id}",
        purpose="exports.download",
        expires_in=timedelta(minutes=10),
        request=request,
    )
    return {"url": url}
```

### Security behavior of `RequiresSignedUrl`

- **Response headers:** Every response produced once routing reaches
  `RequiresSignedUrl` or `token_route_guard` (including `403` errors,
  unhandled `500` responses after verification, and direct
  `Response`/`FileResponse`/`StreamingResponse` returns) is stamped with
  `Referrer-Policy: no-referrer` and `Cache-Control: private, no-store` so
  signed URLs do not leak through `Referer` headers or shared caches.
- **Origin & path safety:** `build_signed_url` and `build_temporary_signed_url`
  resolve the host via `public_origin()` and `trusted_request_origin()` from
  `framework/hosting/simple_module_hosting/pipeline/public_urls.py` — never raw
  `Host` or `X-Forwarded-Host` headers — and validate the relative path with
  `safe_next_or_none()` so relative links cannot navigate off-site.
- **Links that leave the site:** without `host.public_base_url`
  (`SM_PUBLIC_BASE_URL`) or a trusted request host the builders return a bare
  path, which is useless in an email. Pass `require_origin=True` to get an error
  instead.
- **Refused links:** `RequiresSignedUrl` raises `SignedUrlDenied`
  (`simple_module_hosting.auth.signed_url_denied`), a `403` whose `code` is a
  `SignedUrlErrorCode`. Browsers get a translated page that tells an expired link
  from a broken one; API clients get the English `detail`. To offer a new link,
  register an exception handler for `SignedUrlDenied` in
  `register_exception_handlers`.
- **Token guard & `SM031`:** `RequiresSignedUrl` carries `GATE_SIGNED_URL`, so
  `SM031` recognizes the route as explicitly guarded, OpenAPI records
  `x-sm-token: false` and the `signedUrl` security scheme (paired with
  `bearerAuth` or `sessionCookie` on non-public routes), and `token_guard`
  refuses ambient API tokens on non-public routes (or demotes them to anonymous
  on public routes).
