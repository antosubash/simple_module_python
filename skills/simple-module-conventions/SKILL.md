---
name: simple-module-conventions
description: Use when writing or reviewing code inside modules/ in a simple_module_python codebase, hitting type-check or lint failures in module code, or unsure which base class / settings prefix / file structure to use. Triggers on "add a model", "where do settings go", "why is doctor warning", or any edit under modules/.
---

# simple_module_python conventions

The framework relies on these invariants. Every rule here exists because something concrete breaks without it.

## The hard rules

### 1. SQLModel everywhere — both tables and DTOs

```python
from sqlmodel import Field, SQLModel
from simple_module_db.models.base import create_module_base

Base = create_module_base("orders")


class Order(Base, AuditMixin, table=True):  # table
    __tablename__ = "orders_order"
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=200)


class OrderOut(SQLModel):  # DTO — plain SQLModel, no table=True
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
```

On a DTO, `Field(regex=...)` is accepted but never enforced, and `Field(pattern=...)` raises `TypeError`, so check formats with a pydantic `field_validator`. Length and range limits work.

Forbidden in module code: `pydantic.BaseModel` for DTOs, and SQLAlchemy `DeclarativeBase` + `Mapped[...]` / `mapped_column(...)` for tables. Autogenerate, fixtures, Inertia serialization, and the shared mixins all assume the SQLModel metaclass.

### 2. The file-size cap

Treat 300 lines as the design pressure on production `.py`, `.ts`, and `.tsx` files (600 lines for test files; the reference codebase enforces both via `scripts/check_file_size.py` in CI, with `--test-max` to override). When you approach it, **split by responsibility** — don't golf comments and blank lines to squeeze under.

Modules without configuration omit settings, services containers and the
`register_settings` hook. Request them with `smpy create-module --with-settings`
(or `make new-module name=orders ARGS=--with-settings`). When needed,
new module settings and their app-state container live in `core/settings.py`
and `core/services.py`; HTTP dependencies and services live in `web/`. Keep
root lookup files in place and put non-page frontend code in `ui/`. See
[Module layout](https://docs.py.simplemodule.dev/module-layout).
An optional root `__main__.py` provides `python -m <package>` administration.

### 3. Per-module settings: `register_module_settings` → `app.state.<module>`

```python
from simple_module_core.settings.module_settings import register_module_settings


class SiteLockModule(ModuleBase):
    def register_settings(self, app: FastAPI) -> None:
        from site_lock.core.settings import SiteLockSettings  # a DbBackedSettings subclass
        from site_lock.core.state import SiteLockState

        register_module_settings(
            app, "site_lock", SiteLockSettings, lambda s: SiteLockState(settings=s)
        )
```

- Settings are DB-backed: subclass `simple_module_core.settings.settings_base.DbBackedSettings` (no env source). The host hydrates every registered class from the settings table (env → DB → default) before `on_startup`; this works even with the `settings` admin module disabled. Only secrets and process wiring read env. The optional host root secret is resolved before module registration; Users derives purpose-specific token keys from it, outside editable DB settings.
- Import from the framework, not the plugin: `simple_module_core.settings.module_settings`, `simple_module_core.settings.settings_hydrate`, `simple_module_db.queries.stored_settings` (`Setting`, `hydrate_settings_sync` for workers).
- Shared account/invitation origins use `simple_module_hosting.pipeline.public_urls.public_origin`: blank module origins inherit `host.public_base_url`; never derive emailed links from request Host. All auth providers use host cookie-security and post-login policy. Body/rate/CORS host guards reload live through immutable policy snapshots; module rules still apply.
- Cross-module reads are discouraged by convention (no enforcement) — go through the registry or event bus instead.
- The state attribute key is the lowercase package name or the lowercased `meta.name` — the diagnostics check accepts either. For module package `auth` with `meta.name="Auth"`, `app.state.auth` works either way.
- If you override `register_settings` and don't add anything to `app.state.<module>`, `SM012` fires at dev boot.
- Label every settings field for the admin editor in `locales/<lang>.json` under `settings_form` (`title`, `description`, `groups.<slug>`, `fields.<name>.{label,help,choices.<value>}`); without it a label falls back to `Field(title=...)`, then a humanised name, and help to the Python `description` (`docs/framework/settings.md` § Labels and help in the settings editor).

### 4. Framework must not import from plugins

`framework/*` packages are not allowed to `import` from anything in `modules/*`. The doctor raises **SM009 ERROR** if it finds one.

Plugin → framework imports are fine; framework → plugin is the forbidden direction. If framework code seems to need a module's symbol, the symbol belongs in `simple_module_core` or `simple_module_hosting`.

### 5. Construct translated Zod schemas inside hooks, never at module scope

```tsx
// ❌ wrong — freezes against the locale active at first render, forever
const schema = z.object({
  name: z.string().min(1, t('products.validation.name_required')),
});

// ✅ right
export function useProductSchema() {
  const { t } = useT();
  return z.object({
    name: z.string().min(1, t('products.validation.name_required')),
  });
}
```

**Why:** `t()` resolves once when the schema is constructed. Module-scope construction = first-render-locale-only forever, no matter what the user switches to.

### 6. CSRF: `SameSite=Lax` is the baseline; opt in for defence in depth

Starlette's default `SameSite=Lax` session cookie isn't attached to cross-site POST/PUT/DELETE, so forged form-submits are unauthenticated — plain Inertia forms need nothing extra. A module that wants a real token check on its JSON mutations uses the framework primitive instead of rolling its own:

```python
from simple_module_hosting.auth.csrf import RequiresCsrf

router = APIRouter(dependencies=[Depends(RequiresCsrf())])
```

Signed-in sessions receive the token as the `csrfToken` shared prop, and the module's typed client (`api` exported by `pages/api.generated.ts`) echoes it as `X-CSRF-Token` on unsafe same-origin calls — page code adds nothing. The shared token is included even in `only`/`except` partial reloads, and the client reads its current value on every call after login/logout. Anonymous authentication forms must expose their session token explicitly. Call `/api/*` from pages through that client (types from `smpy openapi gen-types`), not raw `fetch()`; `apiFetch` covers routes outside the module's schema.

Both `apiResult(...)` and `apiFetch(...)` return `ApiResult<T>` with response `headers: Headers` on success and failure. Read them with `result.headers.get('Retry-After')` or `.get('Location')`; network failures (`status: 0`) have empty `Headers`.

Safe methods are never checked, and bare test apps without `SessionMiddleware` are exempt.

### 7. Don't call `session.commit()` in service code

The per-request `get_db` dependency auto-commits when there are pending writes. `flush()` only when you need DB-assigned values mid-request. Manual `commit()` double-commits on success and breaks the no-writes-then-rollback optimization.

### 8. Locales: `<package>/locales/<lang>.json`, namespace = lowercase module name

Keys are flattened: `{"browse": {"title": "X"}}` under namespace `orders` becomes `orders.browse.title` at runtime. Pluralize with CLDR suffixes: `_zero / _one / _two / _few / _many / _other`. Only `_other` is required.

Locale-related diagnostics: SM013 (missing file), SM014 (missing keys vs default), SM015 (extra keys), SM016 (invalid JSON / non-string leaves).

### 9. Don't re-enable the silenced ty rules

Projects using `ty` 0.0.100 should globally suppress `missing-attribute`, `missing-union-attribute`, `unsupported-operator`, `unknown-argument`, `no-matching-overload`, `invalid-argument-type`, and `invalid-assignment` in `pyproject.toml`. SQLModel runtime-instruments fields as SQLAlchemy attributes, so the type checker can't see what's there (and `model_config = ConfigDict(...)` clashes with ty's internal `SQLModelConfig` type, which `invalid-assignment` covers). Real bugs surface in tests. Line-level suppressions use ty's rule names, `# ty: ignore[<rule>]`; a mypy-style `# type: ignore[arg-type]` silences nothing under ty.

### 10. Declare external asset origins with `register_csp_sources`

The host CSP blocks any origin you don't declare — a font CDN or tile server your pages load from will silently fail in every host. Declare it in the hook: `registry.add("style-src", "https://rsms.me")`. Fetch directives only (never `default-src` / `base-uri` / `form-action` / `frame-ancestors`); single-token sources, validated at boot.

### 11. Send mail through `simple_module_core.mailer.mail`, never SMTP directly

Build a `MailMessage(to, subject, text)` and send it with `current_mail_sender()` (request code) or `await resolve_mail_sender(db)` (durable handlers, which run in the outbox worker without an app). With no transport installed both return a logging sender, so never guard on "is mail configured"; read `sender.delivers_email` when a screen must hand the link back instead. The `mail` module owns SMTP and its settings. In tests, request the `captured_mail` fixture.

### 12. Read users through the user directory, never `users.models`

Which module holds the accounts depends on the auth provider (`users`, `oidc` or `keycloak`). To name, look up, search or count users, use `get_user_directory(app)` from `simple_module_core.access.user_directory`: `get_many(db, ids, with_roles=...)`, `search(db, term, limit=...)`, `match_ids(term)` (a subquery) and `stats(db, active_window=...)`. Name a user with `DirectoryUser.label`. `roles is None` means the provider does not know them (Keycloak) — refuse anything that needs roles rather than treating the user as role-less. Importing `users.models` from another module silently queries an empty table under Keycloak.

For name-only substring search, use `search(db, term, limit=20, match_email=False)`;
filters apply before the limit, and nameless users do not match through email.
Blank terms still list users. Built-in directories also support `find_by_email(db, email)`
for case-insensitive exact lookup, including inactive accounts. For an unknown provider,
check `isinstance(directory, EmailLookupUserDirectory)` (from the same core module)
before calling it, or use `search(db, email, limit=1, exact_email=True)`.
Third-party providers must accept `match_email` to support name-only search.
See `docs/framework/user-directory.md` for the full contract.

For role catalogs and membership, use `get_role_directory(app)` from
`simple_module_core.access.role_directory`: `list_roles(db)` returns name/label/description
and an optional local UUID; `user_roles(db, user_id)` returns names or `None`
(unknown). Check `editable` before exposing local role assignment controls.
Permission mappings use role names and remain editable for external providers.
OIDC/Keycloak list application names from live `role_mapping` values, exclude
`tenant:*`, and cannot resolve cached users' claim roles. A missing provider
lists no roles and reports unknown membership. Never infer claim roles in an
ID-only `principal_for` lookup.

### 13. Raise domain exceptions from services

Define a per-module base error in `<module>/exceptions.py` or `errors.py` and
subclass it for business failures. Services must not raise `HTTPException`:
CLI commands, tasks and durable handlers need transport-independent failures.
Follow `file_storage`: map errors in endpoints or install HTTP handlers through
`register_exception_handlers(app)`. Preserve status codes, exact JSON bodies,
headers and translation keys when migrating; translate at the request boundary.
Endpoint-level `HTTPException` for pure request validation is fine. Inertia
forms may catch domain errors to report field errors or redirect.

### 14. Every non-GET view route names its API equivalent

Pages refuse API tokens, so a form action must have a token-reachable `/api`
twin. Add `Depends(api_equivalent("PUT", "/api/<module>/{item_id}"))` (method and
path template exactly as registered; one per scope the view acts on; each target
needs a permission gate at least as strict as the view's) or exactly one
`Depends(api_exempt(EXEMPT_LOGOUT))` (also `EXEMPT_AUTH_FLOW`,
`EXEMPT_SELF_ACCOUNT`, `EXEMPT_TOKEN_MANAGEMENT`, `EXEMPT_SETUP`,
`EXEMPT_LOCALE`) from `simple_module_hosting.auth.api_equivalent`. Missing API
route? Add it under the same permissions and service. Check an app with
`view_route_offenders(app)`.

## Related skills

- **simple-module-database** — per-module Base, mixins, session lifecycle
- **simple-module-doctor** — what each `SMnnn` diagnostic code means and how to fix it
