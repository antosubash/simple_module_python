# Sealed secrets

A module that stores a secret in the database (an API key, an SMTP password, a
webhook signing secret) encrypts it with `SealedSecrets` from
`simple_module_hosting.auth.sealed_secrets`. Build one per module and attach it
to the app:

```python
from simple_module_hosting.auth.sealed_secrets import SealedSecrets


class BillingKeyUnreadableError(Exception):
    """No known key opens a stored secret."""


secrets = SealedSecrets(
    "sm_billing",
    label="Billing setting",
    fix="re-save it on /admin/billing/connection",
    unreadable=BillingKeyUnreadableError,
)


class BillingModule(ModuleBase):
    def register_settings(self, app: FastAPI) -> None:
        secrets.attach(app)
```

`secrets.encrypt(plain)` returns the value to store and
`secrets.decrypt(stored, field)` opens it. To seal a settings field on every
write, use `seal` as its serializer:

```python
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

SealedSecret = Annotated[
    str | None,
    AfterValidator(lambda value: value or ""),
    PlainSerializer(secrets.seal, return_type=str),
]
```

- **Keys.** The encryption key is derived from the app's `secret_key` and the
  package name, so one module cannot open another's values. Never change the
  package name (the import package, `sm_billing`, as the add-ons use): it strands
  what is stored.
- **Errors.** A value no key opens raises your `unreadable(field)` error. A value
  with no `enc:` prefix is treated as plaintext from before sealing: it is
  returned, with one warning per field.
- **Workers.** A process that builds no app has no `secret_key` to read. Pass
  `env_fallback=True` to read `SM_SECRET_KEY` (process environment, then the
  project `.env`), or install a source with `secrets.set_provider(...)`.

## Rotating the secret key

1. Set `SM_SECRET_KEY` to the new key and add the old one to
   `SM_PREVIOUS_SECRET_KEYS`, then restart the app and its workers. Old values
   still open; new ones use the new key.
2. Call `secrets.reencrypt(stored, field)` for every stored value and save what
   it returns. `None` means nothing to do.
3. Remove the old key from `SM_PREVIOUS_SECRET_KEYS`.

`SM_SECRET_KEY_PREVIOUS`, the variable the `simple_module_*` add-ons documented
first, is read as well: one key used exactly as given, or a JSON list.

If you never set `SM_SECRET_KEY`, the framework generated one and stored it,
unencrypted, as the system-scope row `host.secret_key` of the `settings_setting`
table. Read it with SQL (`SELECT value FROM settings_setting WHERE scope =
'system' AND key = 'host.secret_key'`). Copy it into
`SM_PREVIOUS_SECRET_KEYS` when you set your own, or the values sealed under it no
longer open.
