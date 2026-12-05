# file_storage

Pluggable file storage with two shipped backends — local filesystem and S3-compatible — plus a browse / upload / download admin UI. Backend selection is per-deployment (DB-backed setting), so you can switch from `filesystem` (dev / single-node) to `s3` (prod) without code changes.

Install `simple_module_file_storage[tasks]` to include the matching
`simple_module_background_tasks` package, then enable `background_tasks` and run
its worker for asynchronous multipart-upload checksums. Run its beat scheduler
as well for upload cleanup jobs.
The extras combine as `simple_module_file_storage[s3,tasks]`. Without
`background_tasks`, uploads still work; completed multipart uploads keep
`checksum_sha256` null. Streamed uploads compute their checksum inline.

Backend selection, filesystem root, and S3 bucket, region, credentials, endpoints,
signature version and addressing style require a coordinated restart of web and worker processes
(#691). Saving these fields persists configuration; it does not move files or
rebuild the web backend. Drain or abort multipart uploads and pause storage traffic
and jobs before changing them, then restart every process before resuming. Workers
read stored settings per task and may otherwise use the new store before the web
process restarts. Existing files must be migrated separately when changing roots
or buckets. The connection check probes the currently active web backend, so it
continues to test the old configuration until restart.

## Filesystem security

On platforms with descriptor-relative filesystem APIs and no-follow support
(including Linux), object operations and multipart scratch files are opened
relative to an anchored storage directory. Each child directory is opened without
following symlinks, reads retain their opened file until the stream is closed,
and atomic writes, deletes, metadata queries and stale-object scans use directory
descriptors. A shard or `.multipart` directory swapped for a symlink cannot
redirect these operations outside the opened store (#1269). Traversing symlinks
below the configured root is refused, including ones pointing inside the store.
Deleting or atomically replacing a leaf symlink can remove the link itself
without accessing its target; stale-object scans skip symlinks.
The configured root itself may be a symlink; its location and parent directories
must be trusted.

Windows and platforms lacking the required `dir_fd`, descriptor listing or
no-follow APIs retain path-based operations and key validation from #1266. That
fallback cannot prevent concurrent symlink/rename races. Restrict filesystem
access to the storage directory and its parents on those platforms.

## ModuleMeta

| Field | Value |
|---|---|
| `name` | `FileStorage` |
| `route_prefix` | `/api/file-storage` |
| `view_prefix` | `/file-storage` |
| `depends_on` | `[]` (optional: `["Settings"]`) |

## Routes

### API

| Method + path | Body / response | Permission |
|---|---|---|
| `POST /api/file-storage/upload` | `multipart` (`file`, optional `public=true`) → `StoredFileOut` (201) | `file_storage.upload` |
| `GET /api/file-storage/files` | `?page=&per_page=&q=&content_type=&sort=` → `StoredFileListOut` | `file_storage.download` |
| `GET /api/file-storage/files/{file_id}` | → `StoredFileOut` | `file_storage.download` |
| `PATCH /api/file-storage/files/{file_id}` | `{"public": bool}` → `StoredFileOut` | `file_storage.upload` |
| `GET /api/file-storage/files/{file_id}/thumbnail` | `?w=` → `image/webp` | `file_storage.download` |
| `GET /api/file-storage/files/{file_id}/download` | → 302 (S3) or stream (filesystem); honours `Range` (see [Range requests](#range-requests)) | `file_storage.download` |
| `DELETE /api/file-storage/files/{file_id}` | → 204 | `file_storage.delete` |
| `GET`, `HEAD /api/file-storage/public/{file_id}[/{filename}]` | bytes (**anonymous**); `HEAD` returns the headers only | none, `public` files only |
| `GET`, `HEAD /api/file-storage/public/{file_id}/thumbnail` | `?w=` → `image/webp` (**anonymous**) | none, `public` files only |

### Listing: search, filter, sort

`GET /files` takes `q` (case-insensitive substring of the original filename;
`%` and `_` match literally), `content_type` (an exact type, or a family
ending in `/` such as `image/`) and `sort` — one of `created_at`, `-created_at`
(default), `name`, `-name`, `size`, `-size` (anything else is a `422`). `name`
sorts case-insensitively; ties break on `id` so pages never overlap. `total`
reflects the filters.

### Thumbnails

`GET /files/{id}/thumbnail?w=` returns a Pillow-resized WebP, aspect ratio
preserved, never enlarged. `w` is clamped to 32–1024 and **snapped up** to one
of `64, 128, 256, 512, 1024` (default 256), so a file has at most five
variants. Only `image/jpeg`, `png`, `webp` and `gif` (first frame) have
thumbnails; everything else, including SVG, is `404`. An undecodable image is
`422 file_storage.bad_image`, and an image over 25 megapixels, or a source over 20 MB, is refused before any
decode (decompression-bomb guard; `DecompressionBombWarning` is an error). Only
JPEG/PNG/WebP/GIF are ever opened (Pillow `formats=` allowlist), the sniffed
format must match the declared type, animated images yield their first frame,
metadata is not carried into the output, and at most two decodes run at once.

Variants are cached **in the storage backend** next to the original, under
`{key}.w{width}.webp`: they survive restarts, are shared by all workers, are
bounded by the width whitelist, inherit the tenant key prefix, and are deleted
with the file. A cache hit never re-reads the original. A concurrent first
request may render twice; both write identical bytes.

### Public files

`StoredFile.public` (default `false`) opts a file into anonymous serving.
Set it with `public=true` on upload or `PATCH /files/{id}`; both need
`file_storage.upload`, so anyone who may add untagged files may publish those files. Tagged files also require their module policy to allow publication. `StoredFileOut` carries
`public` and, while public, `public_url` (`/api/file-storage/public/{id}/{filename}`),
so consumers never build the URL themselves — an `<img src>` on a public page
can use it, or `.../public/{id}/thumbnail?w=256`.

Public file reads are readable cross-origin: any origin, no credentials, `GET`/`HEAD`/`OPTIONS`,
`Range`, `If-Range` and `If-None-Match` allowed, and `Content-Range`, `Accept-Ranges`, `ETag` and
`Content-Length` exposed, so a page on another site can seek in a video or PDF. The DB-backed
setting `public_files_cors` (default on) turns this off without a restart. With the S3 backend a
read can redirect to a presigned bucket URL; the browser then applies the bucket's own CORS
configuration, which you must set on the bucket.

The public routes are exempt from `AuthMiddleware` through
`register_public_routes` (`GET` and `HEAD`; uploads, PATCH and deletes stay gated).
`HEAD` returns headers without a response body and honours `If-None-Match`.
For original files, an unconditional `HEAD` ignores `Range`, checks object
existence and reports the full `Content-Length`, safe content type, disposition
and app ETag from stored metadata without opening the body. S3 `HEAD` also
answers `200` directly. S3 `GET` keeps its presigned `302` redirect for inline-safe
types; active content is streamed with attachment disposition (#1139). A matching
ETag returns `304` before checking backend existence.

Thumbnail `HEAD` never generates a variant. A cached variant supplies its size
through backend metadata, without reading its body, and uses the same app ETag
and cache headers as `GET`. A cold variant returns `200` with `image/webp` and
the width-specific ETag, omitting `Content-Length` because the encoded size is
unknown. Cold probes return `404` for missing originals; non-thumbnail types also
return `404`. A cached variant can still be served when its original is missing.
Invalid image headers, type mismatches and exceeded source/pixel budgets return
`422`. Cold probes retain at most 64 KiB of source headers without decoding
pixels. The shipped backends use a bounded range read; legacy providers without
`get_range` may yield a larger chunk, of which only the prefix is kept.
WebP dimensions are read directly so the probe never allocates a decoder
canvas. Headers extending beyond the probe budget and corruption detectable only by
decoding are validated by the first `GET`; a decodable-looking source may
therefore answer `200` to `HEAD` and later fail `GET` with `422` (#1140).
Third-party backends without the optional `head(key)` metadata method omit the
cached variant's length too.
Serving rules:

- Only `public=True`, non-deleted rows resolve; unknown, private and deleted
  ids are the same `404`, so existence is not leaked.
- Tenancy: an anonymous request binds no tenant, so the single lookup by
  (unguessable) id runs under `all_tenants()` and requires `public=True`.
  Making a file public is the owner's explicit choice to publish it
  cross-tenant; nothing else is reachable this way.
- `Cache-Control: public, max-age=3600`, a checksum `ETag` (`304` on
  `If-None-Match`) and `X-Content-Type-Options: nosniff`.
- Every public response carries `Content-Security-Policy: default-src 'none';
  style-src 'unsafe-inline'; sandbox` (the security-headers middleware
  keeps it and sends the app policy as a second header, so browsers enforce
  their intersection). Only an allow-list of types is
  served `inline` (and redirected on S3): common raster images, PDF, JSON,
  GeoJSON, plain text, CSV, opaque binaries (`application/octet-stream`, zip,
  gzip, protobuf / vector tiles) and `audio/*` / `video/*` / `font/*` minus
  any XML or HTML subtype
  (`INLINE_SAFE_CONTENT_TYPES` / `INLINE_SAFE_FAMILIES`). Everything else —
  HTML, SVG, any XML, scripts, unknown types, and malformed values such as
  `text/html,` — is forced to `Content-Disposition: attachment` and always
  streamed, so stored XSS on the app origin is not possible. The stored type
  is lower-cased and stripped of parameters before the check
  (`media_types.is_active_content`).
- For inline-safe originals, presigning backends (S3) answer `GET` with a `302`
  to the presigned URL, cached for at most half the signature's TTL; filesystem
  backends stream. `HEAD` answers directly on both backends.

### Module-private files (#999)

A module can set `owner_module` through `FileStorageService.upload(...,
owner_module=...)`, `UploadSessionService.create(..., owner_module=...)` (for
resumable multipart uploads, #1285), or `file_storage.contracts.store_path(...,
owner_module=...)` (for worker jobs, #1277). This tag is deliberately absent
from the generic upload and PATCH request schemas: a client cannot choose or
remove a module's policy. Migration `f999a1b2c3d4` adds the nullable column on `file_storage_stored_file`
and migration `c2d8f4a91e30` adds it on `file_storage_upload_session`. Existing
untagged `StoredFile` rows retain uploader / `file_storage.manage` access
(including the uploader's ability to publish), whereas `UploadSession` lookup
always remains scoped to the session's original uploader (`created_by`).

Registration lives in `simple_module_core.access.file_access`, which imports no storage
module. Register once from `register_settings(app)`; the registry belongs to that
app, survives settings hydration, and rejects duplicate or malformed tags.
A consumer may declare `optional_depends_on=[_MODULE_FILE_STORAGE]` (where the
constant is `"FileStorage"`) and register even if storage is absent. If its policy
uses the public `StoredFile` model contract, defer that import until the optional
package is available, as below. Use `depends_on` when storage is mandatory.

A trade-licence example lets its uploader and holders of `guides.review` read the
file, and forbids publishing for everyone, including admins:

```python
from simple_module_core.access.file_access import register_file_access_policy
from simple_module_db.queries.resource_policy import OwnedResourcePolicy

from guides.core.constants import FILE_OWNER_LICENCE, PERM_REVIEW


# In the consuming ModuleBase subclass:
def register_settings(self, app):
    try:
        from file_storage.contracts import StoredFile
    except ModuleNotFoundError as exc:
        if exc.name != "file_storage":
            raise
        return
    register_file_access_policy(
        app,
        FILE_OWNER_LICENCE,  # e.g. "guides.licence"
        OwnedResourcePolicy(StoredFile.created_by, bypass_perm=PERM_REVIEW),
        publishable=False,
    )
```

Upload through the module's service while its request tenant and uploader are
bound, passing the same tag before any file becomes visible:

```python
from fastapi import Depends, File, UploadFile

from file_storage.contracts import FileStorageService, get_file_storage_service
from guides.core.constants import FILE_OWNER_LICENCE


async def upload_licence(
    upload: UploadFile = File(...),
    files: FileStorageService = Depends(get_file_storage_service),
):
    stored = await files.upload(upload, owner_module=FILE_OWNER_LICENCE)
    return {"file_id": stored.id}
```

Both the service and its FastAPI dependency are public exports of `file_storage.contracts`.
Trusted service callers remain responsible for their own authorization. The
registry-backed service refuses `public=True` for a never-publishable or unknown
tag before writing bytes. A service constructed directly should receive the
app's registry via `policies=file_access_policies(app)` when publishing tagged
uploads. Uploads with a tag may be stored privately before its policy is loaded;
generic routes hide them until the matching policy is registered. Services constructed with `principal=` also check `ACTION_PUBLISH` on tagged
public uploads: one-shot uploads compensate the backend write on denial, while
resumable multipart `complete()` checks `ACTION_PUBLISH` before assembling the
parts so staged parts remain intact for an authorized retry.

Policies implement the existing `ResourcePolicy` protocol and receive the
request's resolved `ResourcePrincipal` (including token scope limits). Their
`filter(principal, action, stmt)` narrows SELECTs over `StoredFile`; use
`ACTION_VIEW`, `ACTION_DELETE` from `simple_module_core.access.resources` and
`ACTION_PUBLISH` from `simple_module_core.access.file_access`. Unpublishing uses
`ACTION_EDIT`. As with `RequiresResource`, SQL filtering is authoritative;
a false `can()` result falls back to the action filter, allowing EXISTS/share
policies. Filters must preserve the incoming statement and agree with `can()`.
The example's stock policy also permits deletion and unpublishing by the owner
or reviewer; implement action-specific filters if only the owner may delete.

Generic route permissions (`file_storage.download`, `.upload`, `.delete`) still
apply. A tagged file's policy replaces the uploader/manage row scope; manage is
not an implicit bypass. A policy can grant a reviewer access to someone else's
file without granting manage. Tenant and soft-delete filters remain in force.
Invisible metadata, downloads, thumbnails and mutations return 404; an action
denied on a visible file returns 403. Bulk deletion skips inaccessible or
action-denied rows. Lists, pagination totals, browse facets and byte totals are
filtered in SQL before returning any data. Policy-filtered aggregate results
are not shared through the tenant-wide aggregate cache.

Unknown tags fail closed, including after removing the owning module. With
`publishable=False`, publish attempts by readers return 403, and by callers who
cannot read the file return 404. Unpublishing remains available to principals
allowed `ACTION_EDIT`. Already-public rows under such a policy remain flagged
public in metadata, but every anonymous public route (named URLs and thumbnails
included) returns 404. No automatic data rewrite occurs. Previously cached bytes
and issued object-store URLs retain their existing cache/signature lifetime.

For a publishable tagged file, anonymous serving additionally requires the
policy's `ACTION_VIEW` filter to admit `ResourcePrincipal(user_id=None)`; setting
`public=True` alone does not bypass a module's read policy. A publishable policy
can admit anonymous view requests itself; the public lookup still requires
`public=True`. Anonymous lookups always use an anonymous principal even when
the browser has a signed-in session.

### Range requests

Whenever bytes stream through the app (the download endpoint on a
non-presigning backend, and the public route for filesystem backends or active
content), a single `Range` is honoured so COG / PMTiles readers can fetch
just the tiles they need:

- `bytes=a-b`, `bytes=a-` and the suffix form `bytes=-n` answer `206 Partial
  Content` with `Content-Range: bytes a-b/size` and the slice's
  `Content-Length`. An end past the object is clamped to `size - 1`.
- A range starting at or past the end (or `bytes=-0`) is `416` with
  `Content-Range: bytes */size`.
- Multiple ranges, another unit, or a malformed header are ignored and the
  whole file is sent with `200` (RFC 9110 allows this). So is a request whose
  `If-Range` does not match the current `ETag`.
- Streamed responses advertise `Accept-Ranges: bytes`. Auth, `ETag`,
  `Content-Disposition`, `Cache-Control` and CSP headers are the same as for
  the full response.

Redirected (presigned) downloads are served by the object store, which handles
`Range` itself. Always redirecting large downloads to a presigned URL, as an
opt-in setting, is not implemented.

### Direct, resumable uploads

Cancelling an upload while its session lookup is pending prevents it from starting
transport or offering a resume prompt. Completed queue rows and their retained
browser files are cleared after the file-list reload finishes; failed rows keep
their files available for retry (#695, #588).

Files above `direct_upload_threshold_bytes` (default 64 MiB) upload in parts through a *session*, so a dropped connection or a reload loses at most one part. The Files page does this automatically; API clients drive it themselves. All routes need `file_storage.upload` and act only on the caller's own unowned sessions (anyone else's id, or a module-owned session created with `owner_module`, answers 404 — only the owning module resumes, uploads parts for, completes, or aborts its sessions, #1289).

| Route | Purpose |
|---|---|
| `POST /api/file-storage/uploads` `{filename, content_type, total_size, public}` | Open a session. Checks the content-type allow-list, `max_direct_upload_bytes` (default 10 GiB) and the quota (stored bytes plus the declared size of every still-open session). Returns `part_size` (16 MiB, grown so the file needs at most 10,000 parts) and `total_parts`. |
| `GET /uploads/{id}` | The session plus the parts the backend holds — the source of truth for resuming. |
| `POST /uploads/{id}/part-urls` `{parts: [n]}` | Where to PUT each part: presigned S3 URLs (`direct: true`, bound to the part's length) or the app's own part route. Only part numbers `1..total_parts`. |
| `PUT /uploads/{id}/parts/{n}` | Filesystem backend only: the part body, relayed through the app (capped at that part's exact size). |
| `POST /uploads/{id}/complete` `{parts: [{n, etag}]}` | Assemble, verify, create the `StoredFile`, publish `FileUploaded`. The assembled size must equal `total_size`; the maximum and the quota are re-checked against the stored object, and a violation deletes it. Retrying a completed session returns the same file. |
| `DELETE /uploads/{id}` | Abort and discard the parts. |

Sessions expire after `upload_session_ttl_seconds` (24 h). With `background_tasks` installed, the hourly beat task `file_storage.reap_stale_uploads` aborts expired sessions and, on S3, orphaned multipart uploads older than twice the TTL that have this module's key shape and no active session (a bucket shared with other applications is left alone); without it, `POST /uploads` aborts the caller's own expired sessions. Completed and aborted session rows are deleted `upload_session_retention_days` (default 7) after their expiry, by the same task or, without `background_tasks`, by the caller's next `POST /uploads` (own rows only). `file_storage.compute_checksum` fills `checksum_sha256` after completion when `background_tasks` is installed; its post-commit broker publish runs off the event loop with bounded timeouts and no retries so an unreachable broker logs a warning and never hangs upload completion (#1288).

In the browser, parts go four at a time with per-part retry and backoff. The session id is kept in `localStorage` keyed by file name, size and last-modified time; after a reload, select the same file again and the page offers **Resume upload** or **Start over**. (Browsers cannot keep a file handle across a reload, so the file must be picked again.)

Known limitations:

- Two simultaneous `PUT`s of the same part on the filesystem backend can leave the part's data and ETag from different writers; `complete` then reports a mismatch and the client re-sends the part.
- The resume key is file name, size and last-modified time, so two tabs uploading an identical file share one session.
- A part shorter than expected is stored and refused with 400; it stays until the client re-sends the part (the resend overwrites it), and `complete` flags it as mismatched.

#### S3 setup

Parts are PUT by the browser straight to the bucket, so:

- **CORS** on the bucket must allow `PUT` from the app's origin and expose `ETag`:
  ```json
  [{"AllowedOrigins": ["https://app.example.com"], "AllowedMethods": ["PUT"],
    "AllowedHeaders": ["*"], "ExposeHeaders": ["ETag"], "MaxAgeSeconds": 3000}]
  ```
- `s3_public_endpoint_url` is the endpoint browsers reach, when it differs from the one the server uses (`s3_endpoint_url`, e.g. an in-cluster MinIO hostname). Presigned URLs are signed for it, and the redirect for presigned downloads uses it too. Blank falls back to `s3_endpoint_url`.
- The endpoint's origin is added to the CSP `connect-src` automatically; `virtual` also allows the bucket-prefixed host. With AWS defaults, `path` allows the origin botocore resolves for the configured region plus `https://s3.amazonaws.com`, deduplicated when they match; other styles allow the bucket's virtual-hosted names.
- CSP follows the running backend's S3 settings until restart, so saving endpoint, bucket, region or addressing-style changes keeps the current presigned upload origins allowed until those changes take effect.

New settings: `direct_upload_threshold_bytes`, `max_direct_upload_bytes`, `multipart_part_size_bytes`, `upload_session_ttl_seconds`, `upload_session_retention_days`, `s3_public_endpoint_url`. A backend opts in with `supports_direct_upload = True` and the `DirectUploadBackend` methods in `file_storage.contracts.service`; without it, `POST /uploads` answers 501 and the page never uses sessions.

### View

| Method + path | Inertia component | Permission |
|---|---|---|
| `GET /file-storage/` | `FileStorage/Browse` | `file_storage.download` |

## Public contracts

```python
from file_storage.contracts import (
    StoredFile,
    StoredFileOut,
    StoredFileListOut,
    FileUploaded,
    FileDeleted,
    StorageBackend,
    StorageError,
    StorageNotFoundError,
    StorageBackendError,
    NotSupportedError,
    ConfigurationError,
)
```

| Class | Purpose |
|---|---|
| `StoredFile` | Public table-model contract for constructing resource policies. |
| `StoredFileOut` | File metadata: `id`, `key`, `filename`, `content_type`, `size_bytes`, `backend`, `checksum_sha256`, `uploaded_by`, `created_at`, `public`, `public_url`. |
| `StoredFileListOut` | `items`, `total`, `page`, `per_page`. |
| `FileUploaded` (event) | `file_id`, `key`, `backend`, `size_bytes`, `uploaded_by`. Topic: `file_storage.file.uploaded`. |
| `FileDeleted` (event) | `file_id`, `key`. Topic: `file_storage.file.deleted`. |
| `StorageBackend` (Protocol) | The backend interface (see [Writing your own backend](#writing-your-own-backend)). |
| `StorageError` + subclasses | Raise these from a backend; the API maps them to 404 / 415 / 500. |

## Models

`StoredFile` (table `file_storage_stored_file`)

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` | PK |
| `tenant_id` | `str(50)` | owning tenant, from `MultiTenantMixin` |
| `key` | `str(512)` | backend-relative path; **unique per tenant** |
| `filename` | `str(255)` | original upload filename |
| `content_type` | `str(128)` | sniffed / declared MIME type |
| `size_bytes` | `int` | |
| `backend` | `str(32)` | `"filesystem"` or `"s3"` — recorded at upload time |
| `checksum_sha256` | `str(64) \| null` | computed during stream-upload; **null** for a direct (multipart) upload until `file_storage.compute_checksum` runs (never, without `background_tasks`) |
| `public` | `bool` | default `false`; opt-in anonymous serving |
| `extra_metadata` | `dict` | per-backend extras |
| audit + soft-delete | from `AuditMixin` + `SoftDeleteMixin` | |

Indexes on `(tenant_id, key)` (unique), `tenant_id`, `created_by`, `is_deleted`.

## Multi-tenancy

`StoredFile` is [`MultiTenantMixin`](/framework/multi-tenancy) (#383). Every
route acts for the request's active tenant: another tenant's file id answers
`404` exactly like an unknown one, listings and the browse screen's totals and
facets count only the tenant's rows, and bulk delete skips ids it cannot see.
The aggregate cache is keyed per tenant, and a write drops only the slots of
the tenants it wrote (plus the unscoped slot).

New storage keys are `{tenant_id}/YYYY/MM/DD/<uuid><ext>`, so each tenant's
objects live under their own backend prefix. Rows written before the adoption
migration keep their un-prefixed key (the column stores the full path) and were
back-filled into `DEFAULT_TENANT_ID` (branding's system images into the
platform owner, below). A single-tenant install (`multi_tenant`
off) stamps uploads with `DEFAULT_TENANT_ID` and reads every row; with
`multi_tenant` on and no tenant bound, an upload fails closed *before* any
bytes reach the backend.

**Platform files.** Files that belong to the install rather than to a tenant —
branding's *system* logo and favicon — are written and read with `platform=True` on
`FileStorageService.upload` / `get` / `download` / `delete`. They are owned by
`PLATFORM_TENANT_ID` (`"platform"`, exported by `simple_module_db`) and looked
up under `all_tenants()` **restricted to that owner**, so they resolve from
anonymous requests while no tenant's file can be reached that way. The id is
reserved — `is_valid_tenant_id` refuses it, so no request, header, claim, task
message, `default_tenant` setting or `tenants` organisation can ever be bound
to it — and it is distinct from `DEFAULT_TENANT_ID`, the owner of a
single-tenant install's ordinary rows. The adoption migration made only the
files the system branding settings referenced platform files; every other
existing row went to `DEFAULT_TENANT_ID`. **Never re-stamp platform rows**: a
script adopting `default_tenant` must update `WHERE tenant_id = 'default'`,
never every row.

The bypass covers only the platform row. `platform_scope` flushes the
session's other pending writes *before* lifting isolation — so they are
stamped with, and checked against, the bound tenant as usual — and turns
autoflush off inside, so a platform read cannot carry them through unguarded.

Platform files are not listed on any tenant's Files screen. A tenant's own
branding images are ordinary tenant files (no `platform=True`), uploaded and
served in that tenant's scope.

The audit-log label resolver names files across tenants on purpose: the audit
log is a platform screen over every tenant's entries, each of which already
records the filename.

The optional checksum task and upload reaper use the background-tasks worker.
Any task that touches `StoredFile` outside a request must run under
`tenant_context(row.tenant_id)` for per-tenant work, or `all_tenants()` for a
deliberate platform-wide sweep.

## Synchronous worker API

Install the `[tasks]` extra and configure the background-tasks worker normally.
`file_storage.contracts` lazily exports `store_path`, `open_local`,
`presigned_url`, and `delete_file` for synchronous task bodies (#708, #1277):

```python
from simple_module_db import tenant_context
from file_storage.contracts import delete_file, open_local, presigned_url, store_path

with tenant_context(tenant_id):
    stored = store_path("output.tif", content_type="image/tiff", owner_module="my_module")
    with open_local(stored.id) as local_path:
        process_raster(local_path)
    url = presigned_url(stored.id, ttl_seconds=300)  # S3-compatible backends
    delete_file(stored.id)
```

`store_path(source, *, filename=None, content_type="application/octet-stream",
public=False, owner_module=None)` accepts a string/path-like path or binary
stream and returns `StoredFileOut`. Paths default to their basename; streams use
their `name` basename or require an explicit filename. Streams are read from
their current position and remain open. The API reuses MIME, size, quota,
`owner_module`, and SHA-256 checks, with an independent transaction. Because
workers do not load the web app's `FileAccessPolicyRegistry`, tagged worker
uploads (`owner_module=...`) only support `public=False`; passing `public=True`
with `owner_module` fails closed with `PermissionDenied`. It returns after
commit and publishes `FileUploaded` on the worker event bus only after a
successful commit. Flush or commit failures attempt to delete the uploaded
object; an uncertain commit outcome is checked in a fresh session first. If that
check cannot reach the DB, the object is preserved for reconciliation. Cleanup
failures are logged without replacing the original error. Settings are hydrated
from the DB through the existing worker cache (normally refreshed within 30
seconds), and calls reuse the worker thread's event loop and pooled engine.

`delete_file(file_id)` durably soft-deletes the `StoredFile` row in an
independent transaction and then runs best-effort post-commit cleanup to remove
the backend object and cached thumbnails (retaining objects on backend mismatch
and logging cleanup failures) before publishing `FileDeleted` on the worker
event bus. Missing and cross-tenant IDs raise `StoredFileNotFoundError`.

All four operations inherit the caller's tenant context. A strict multi-tenant
install refuses unscoped access; missing and cross-tenant IDs behave alike.
Reads reload metadata by ID and refuse a file recorded against another backend.
`open_local(file_id)` closes the metadata transaction before downloading, yields
a path inside a private temporary directory, and removes the directory on
normal exit, download failure or a consumer exception. Budget temporary disk
space for the entire downloaded object. `presigned_url(file_id, *,
ttl_seconds=None)` uses `s3_presign_ttl_seconds` unless overridden with a positive
TTL; unsupported backends (including filesystem) raise `NotSupportedError`.
These sync functions are for task bodies, not async handlers running on the
worker loop itself.

S3 server-side `put` switches to multipart above
`direct_upload_threshold_bytes`, even for streams whose size is unknown. It
spools only the threshold prefix and one part at a time (each spills to disk
above 10 MiB). Spool I/O runs in worker threads; cancellation waits for
in-flight I/O before closing its file. Each server-side multipart upload reuses
one S3 client through completion or abort, allowing connection-pool reuse
without sharing a client across requests or event loops. Part size comes from
`multipart_part_size_bytes`, grown for known
sizes to fit 10,000 parts; unknown-size streams abort if they exceed that bound.
Declared nonzero sizes must match the bytes read. Multipart is also used above
S3's single-PUT limit, even if the threshold was configured higher. Stream,
part-upload and completion failures, including cancellation, attempt abort
without masking the failure. Worker uploads still honor `max_file_size_bytes`
(default 100 MiB): raise that existing DB limit for multi-GB outputs.
`StoredFile.size_bytes` is a `BIGINT` since migration `f5b1c3e8a207` (it was a
32-bit `INTEGER` on PostgreSQL, which refused files of 2 GiB or more), and the
S3 backend's `put` goes multipart, so objects beyond 5 GiB work end to end.

Migration `f6c2d4e8b109` adds an index on `(tenant_id, is_deleted,
created_at DESC, id)` for the default live-file browse order. It extends the
shared `file_storage@head` trunk; apply with `upgrade heads`. Other sort orders
and filtered searches may still require sorting.

A process killed mid-upload cannot run compensation. Its incomplete multipart
upload is an orphan like an abandoned browser one, and the upload reaper aborts
it once it is older than twice `upload_session_ttl_seconds` (48 hours by
default), which no real put runs for.

## Settings

DB-backed via `register_module_settings`; pydantic defaults seed at boot. Live edits under Files at `/admin/settings/`.

| Field | Default | Purpose |
|---|---|---|
| `backend` | `"filesystem"` | active backend id (`filesystem` \| `s3`) |
| `fs_root_path` | `"./uploads"` | root dir for the filesystem backend (resolved against the process working directory) |
| `s3_bucket` | `""` | required when `backend="s3"` |
| `s3_region` | `""` | required when `backend="s3"` |
| `s3_access_key_id` | `""` | optional — falls back to env / IAM if empty |
| `s3_secret_access_key` | `""` | optional |
| `s3_endpoint_url` | `""` | optional — set for MinIO / Cloudflare R2 |
| `s3_signature_version` | `"s3v4"` | presign signature version; pinned so custom endpoints get SigV4 |
| `s3_addressing_style` | `"auto"` | bucket addressing: `auto` (botocore decides), `path` (`<host>/<bucket>`, needed by MinIO, NetApp StorageGRID and most on-prem stores) or `virtual` (`<bucket>.<host>`); requires a coordinated web/worker restart; env name for `smpy settings import-from-env`: `SM_FILE_STORAGE_S3_ADDRESSING_STYLE` |
| `s3_presign_ttl_seconds` | `300` | TTL for presigned `GET` URLs |
| `max_file_size_bytes` | `100 * 1024 * 1024` | upload limit (100 MB) |
| `quota_bytes` | `None` | Enforced on plain and resumable uploads: stored bytes plus unexpired active session reservations; `None` means unlimited aggregate storage. Usage follows file-listing tenant scope; platform uploads count platform-owned files separately. Postgres advisory locks and SQLite writer locks serialize quota admissions until the recording transaction commits. SQLite lock contention or a stale WAL snapshot returns a retryable `409` with code `file_storage.storage_busy`. Rejected plain uploads delete the uploaded object. |
| `allowed_content_types` | `None` | optional MIME-type whitelist; `None` ⇒ any |

## Backends

### Filesystem (default)

Stores files on local disk under `fs_root_path`, sharded by the first two characters of the storage key (`<root>/ab/abcd1234...`) so a single directory doesn't blow up `readdir`. Path traversal is blocked. `presigned_get_url()` is unsupported — downloads stream through the API process.

#### Docker persistence

The reference image and both `smpy new` image layouts link the default
`./uploads` directory to `/app/data/uploads`. The reference `docker-compose.yml`
and `make docker-app` mount `/app/data` on a named volume. Scaffolded SQLite
and Postgres stacks do the same, sharing that volume with worker/beat when
background tasks are selected. Uploads therefore survive container recreation
without changing the DB-backed `fs_root_path` setting. Keep the named volume;
`docker compose down -v` removes it and its files.

Existing deployments must copy files from their old container's upload directory
into the volume's `uploads/` directory **before** removing that container. This
change does not move existing uploads automatically. If `fs_root_path` has been
customized, set it to `/app/data/uploads` under Files in `/admin/settings/`, or
mount persistent storage at the custom path. All processes that run storage
tasks need the same files and a writable directory for the container's app user
(UID 10001).

### S3

Async client built on `aioboto3`. `aioboto3` is an **optional** dependency — install with `uv add --optional s3 aioboto3` (or include it in your deployment's lockfile). Works against AWS S3 and any S3-compatible provider (MinIO, Cloudflare R2, …) by setting `s3_endpoint_url`. `presigned_get_url()` returns a time-limited URL so downloads don't have to round-trip through the API.

For multi-object writes and deletes (such as publishing or pruning a static-site bundle), use `backend.put_many(items, max_concurrency=16)` (with `PutItem` from `file_storage.contracts`) and `backend.delete_many(keys)` (#1304). On S3, each batch opens a single `aioboto3` client context — `put_many` uploads concurrently under a semaphore and `delete_many` uses S3 `DeleteObjects` in chunks of up to 1,000 keys.

### Writing your own backend

Implement the `StorageBackend` protocol and decorate a factory with
`register_backend`. Fill in the methods with calls to your storage provider.

```python
from collections.abc import AsyncIterator

from file_storage.backends import register_backend
from file_storage.contracts import NotSupportedError, StorageBackend


class GcsBackend(StorageBackend):
    backend_id = "gcs"
    supports_presigned_url = False

    async def put(
        self, key: str, stream: AsyncIterator[bytes], *, content_type: str, size: int
    ) -> None: ...

    async def get(self, key: str) -> AsyncIterator[bytes]: ...
    async def get_range(self, key: str, start: int, end: int) -> AsyncIterator[bytes]: ...
    async def delete(self, key: str) -> None: ...
    async def exists(self, key: str) -> bool: ...

    async def presigned_get_url(
        self,
        key: str,
        ttl_seconds: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        raise NotSupportedError


@register_backend(GcsBackend.backend_id)
def build_gcs_backend(settings) -> StorageBackend:
    # Read any provider configuration here. settings is a FileStorageSettings instance.
    return GcsBackend()
```

`get` and `get_range` must stream in bounded chunks (never buffer the whole
object) and raise `StorageNotFoundError` from the awaited call, before the
first byte. `get_range(key, start, end)` uses HTTP semantics — `end` is
inclusive — and receives an already-validated `0 <= start <= end < size`. A
backend without `get_range` still works: the endpoints then ignore `Range`.

Import the module containing the decorated factory before file storage starts,
for example from your extension module's `register_settings` hook. Set
`file_storage.backend` to `gcs` in `/admin/settings/` and restart the app and
any workers that use this backend. Import the factory module in those worker
processes too. Each process resolves the configured backend from its registry.

## Permissions

| Code | Granted to | Purpose |
|---|---|---|
| `file_storage.upload` | `user`, `admin`, `tenant:member`/`admin`/`owner` | upload files |
| `file_storage.download` | `user`, `admin`, `tenant:member`/`admin`/`owner` | list / get / download |
| `file_storage.delete` | `admin`, `tenant:admin`, `tenant:owner`; also `user` when `multi_tenant` is off | delete |
| `file_storage.manage` | `admin`, `tenant:admin`, `tenant:owner` | act on every file in the active tenant, not only one's own |

With `multi_tenant` on, delete is an organisation-admin act: the platform
`user` role, which every account holds, does not carry it (it would hand it to
every tenant member). With `multi_tenant` off the install is the only tenant,
so `on_startup` maps `file_storage.delete` onto `user` and ordinary users keep
deleting their files.

**Ownership.** Untagged files retain uploader / `file_storage.manage` access
on every authenticated route. Tagged files use their registered module policy,
as described in [Module-private files](#module-private-files-999). Generic
services resolve the request's resource principal; trusted service callers
(such as branding and reapers) remain responsible for their own authorization.
Counts, facets and displayed byte totals include only visible rows; quota
admission still measures all files in the tenant.

## Menu

| Label | URL | Icon | Section | Group | Order | Roles |
|---|---|---|---|---|---|---|
| `Files` | `/file-storage` | `files` | `SIDEBAR` | `Content` | `40` | `["admin", "tenant:owner", "tenant:admin", "tenant:member"]` |

## Events

The module **publishes**:

- `FileUploaded(file_id, key, backend, size_bytes, uploaded_by)` — after the row is committed.
- `FileDeleted(file_id, key)` — after delete (soft or hard) commits.

Subscribe from any other module's `register_event_handlers`:

```python
from file_storage.contracts import FileUploaded


class MyModule(ModuleBase):
    def register_event_handlers(self, bus, app):
        bus.subscribe(FileUploaded, self._on_uploaded)

    async def _on_uploaded(self, event: FileUploaded) -> None: ...
```

## Inertia pages

- `FileStorage/Browse.tsx` — file list + upload dropzone; handles the upload progress + delete confirmation flow. Each row shows a "Public" badge and a make public / make private action.
- `ui/components/UploadDropzone.tsx` — drag-drop upload child component.

## Locales

Top-level keys in `file_storage/locales/en.json`: `browse`, `table`, `actions`, `delete_dialog`, `toasts`, `errors`. The `errors` namespace is keyed by error *code* (`not_found`, `too_large`, `bad_type`, `backend_error`, `bad_image`) so the UI can render a deterministic message per `StorageError` subclass.

### Changing storage providers or locations

Storage uses one active backend configuration; it does not retain or resolve
historical configurations. A stored file records the provider ID (`filesystem`
or `s3`), not the filesystem root, bucket, endpoint, or credentials. When its
provider ID differs from the active provider, downloads, public reads and
thumbnails fail with HTTP 409 and a translated message that the file is stored
on a backend that is no longer configured. Checksum jobs also refuse the read.
Deleting such a file still soft-deletes its row, but skips the original object
and thumbnail deletion and logs a warning. Retain the old store for manual
cleanup; the object reaper only handles the active provider.

Changes within the same provider (for example a different filesystem root or
S3 bucket) cannot be detected by this check. Do not switch locations while
existing rows still depend on the old location. Upload sessions do not record
a backend ID: finish or abort all active multipart sessions before any backend
or location change, including sessions belonging to other users and tenants.

For a manual migration, pause uploads and background storage jobs, drain active
multipart sessions, and back up the database and both stores. Copy originals
and any thumbnail variants to the destination under exactly the same object
keys, including tenant prefixes; verify sizes and checksums before switching.
When changing provider type, update the affected `StoredFile.backend` values to
the destination provider ID in a controlled database maintenance transaction
only after verifying the copies. Configure the destination, restart application
and worker processes, and verify authenticated/public downloads, ranged reads,
thumbnails and deletion before resuming writes. Keep the source and backups
until verification is complete, then remove source objects explicitly. There
is no automatic migration command or historical-backend registry.

The Files navigation entry requires `file_storage.download`, matching the browse
route (#698). It is available to permitted ordinary users on single-tenant
installs as well as tenant members; role names do not independently gate it.
