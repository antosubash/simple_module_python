# Deprecations

Every compat shim carries a removal release and the test suite enforces it (#515).

```python
from simple_module_core.runtime.deprecation import deprecate, deprecated, deprecated_module


@deprecated(remove_in="0.1.0", use="new_fn()")
def old_fn(): ...  # warns on call; classes warn on instantiation


deprecated_module("pkg.old", remove_in="0.1.0", use="pkg.new")  # module scope of a shim module

_OLD_FORM = deprecate("old form of X", remove_in="0.1.0", use="new form")
_OLD_FORM.warn()  # in the code path kept for old callers
```

All three register in one registry. `host/tests/test_deprecation_expiry.py`
imports every shim and **fails once the installed `simple_module_core` version
reaches any registered `remove_in`**, so a shim cannot silently outlive its date:
that release either deletes it or moves the date on purpose. A new shim must be
added to that test's import list. Module-layout aliases are discovered automatically.
Non-Python fallbacks are registered explicitly by the test.

Layout aliases also feed `smpy fix-imports`, which rewrites old import paths in an
app (`docs/guide/upgrading.md`). Its table is frozen into
`framework/cli/simple_module_cli/updates/import_renames.json` so the CLI keeps no
dependency on core; after adding or updating a layout shim run
`uv run python scripts/gen_import_renames.py` (the expiry test fails while live
entries are stale; historical entries are preserved when shims are deleted so
`smpy fix-imports` keeps working after removal).

## How long a shim lives

A shim stays until **both** limits have passed:

- the next minor version (`remove_in="0.1.0"`, never a patch such as `0.0.56`), and
- 90 days after it first shipped.

Releases can be days apart while apps upgrade every few months, so a window counted
only in releases can close before anyone sees the warning (#1496).

The layout shims added for the framework's domain areas stay until **0.1.0** and at
least **2027-03-22**. `test_layout_shims_stay_until_the_promised_date` fails if one is
deleted earlier. `test_layout_shims_leave_in_a_minor_release` refuses a patch version in
`remove_in`. The 90 days of a later shim are not checked: work them out when you add it.

The next minor release is `0.1.0`, so `test_no_shim_outlives_its_remove_in_release`
blocks that release (and any `0.1.0` pre-release) until the shims are removed.
Do not cut `0.1.0` or a pre-release of it before 2027-03-22.
If it must ship earlier, first move these shims' `remove_in` to the next minor
(`0.2.0`) in their `deprecate(...)` / `deprecated_module(...)` calls, run
`uv run python scripts/gen_import_renames.py`, and keep them.

## Removed early (#989)

The shims previously scheduled for 0.1.0 have been removed. Old imports fail;
the pre-admin view URL redirects are gone. See the Unreleased **Removed** section
in [the changelog](https://github.com/antosubash/simple_module_python/blob/main/CHANGELOG.md)
for every removed name and its replacement.

- Use framework settings registration/hydration and the settings module's area paths.
- Use `simple_module_hosting.auth.permissions.RequiresPermission`: multiple keys have
  **any-of** semantics. `PermissionService.set_user_permissions` owns invalidation.
- Declare anonymous routes through `register_public_routes`; providers no longer
  contribute `get_public_paths`.
- Define `register_event_handlers(self, bus, app)` and pass `app` explicitly.
  Workers pass `None`; subscribe durable handlers before an `app is None` return.
- Use `optional()` for Inertia props, `ResourceType.share_roles` for share roles,
  and `simple_module_core.web.redirect_safety.safe_next` for safe redirects.

`ModuleMeta.requires_framework=None` permanently means **no version constraint**;
only its deprecation was removed. A declared range is still checked at boot.

`simple_module_hosting.config.settings.Settings`, `simple_module_hosting.boot._registrations`,
`simple_module_core.web.public_routes`, `simple_module_core.modules.versioning` and
`simple_module_core.access.resources` are live implementations, not import-path shims.
They remain; only their deprecated compatibility paths were removed.
