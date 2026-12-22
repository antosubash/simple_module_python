"""Stored-secret encryption and key rotation (``auth.sealed_secrets``)."""

from __future__ import annotations

import gc
import json
from base64 import urlsafe_b64encode
from hashlib import sha256
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from simple_module_hosting.auth.sealed_secrets import (
    ADDON_PREVIOUS_ENV,
    ENC_V1,
    ENC_V2,
    PREVIOUS_ENV,
    SealedSecrets,
    clear_env_cache,
    is_sealed,
    previous_secrets,
)

SECRET = "known-answer-secret"
# Computed independently (hmac + hashlib, RFC 5869) for info "sm_billing:settings"
# and "sm_ai:settings". A change here strands every secret the add-ons stored.
BILLING_KEY = "jyW-hNbxkQSmj-bydTrm4H16M1RJp3qx3C7DIKNIyBs="
AI_KEY = "W2Yh0coaqyeRO3XsFj33EYUfd_hXaKo1ciNOckuk8LQ="


class UnreadableError(Exception):
    def __init__(self, field: str) -> None:
        super().__init__(f"{field} is unreadable")
        self.field = field


def make(package: str = "sm_billing", *, secret: str = SECRET, **kwargs) -> SealedSecrets:
    box = SealedSecrets(
        package, label="Billing setting", fix="re-save it", unreadable=UnreadableError, **kwargs
    )
    box.set_provider(lambda: secret)
    return box


def v1(plain: str, secret: str = SECRET) -> str:
    key = urlsafe_b64encode(sha256(secret.encode()).digest())
    return ENC_V1 + Fernet(key).encrypt(plain.encode()).decode()


def app_with(secret: str, previous: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        settings=SimpleNamespace(secret_key=secret, previous_secret_keys=previous)
    )
    return app


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for name in ("SM_SECRET_KEY", PREVIOUS_ENV, ADDON_PREVIOUS_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SM_PROJECT_ROOT", str(tmp_path))
    clear_env_cache()
    yield
    clear_env_cache()


@pytest.mark.parametrize(("package", "key"), [("sm_billing", BILLING_KEY), ("sm_ai", AI_KEY)])
def test_writes_are_v2_under_the_known_key(package, key):
    stored = make(package).encrypt("pw")
    assert stored.startswith(ENC_V2)
    assert Fernet(key.encode()).decrypt(stored.removeprefix(ENC_V2).encode()) == b"pw"


def test_round_trip_and_one_modules_value_does_not_open_in_another():
    stored = make("sm_billing").encrypt("sk_test_123")
    assert "sk_test_123" not in stored
    assert make("sm_billing").decrypt(stored, "key") == "sk_test_123"
    with pytest.raises(UnreadableError) as exc:
        make("sm_ai").decrypt(stored, "key")
    assert exc.value.field == "key"


def test_v1_opens_and_warns_once_per_field(caplog):
    box = make()
    assert box.decrypt(v1("old"), "a") == "old"
    box.decrypt(v1("old"), "a")
    box.decrypt(v1("old"), "b")
    warnings = [r.getMessage() for r in caplog.records]
    assert warnings == [
        "Billing setting 'a' is stored in the v1 format; re-save it",
        "Billing setting 'b' is stored in the v1 format; re-save it",
    ]


def test_plaintext_passes_with_one_warning_that_does_not_show_it(caplog):
    box = make()
    assert box.decrypt("sk_plain", "key") == "sk_plain"
    box.decrypt("sk_plain", "key")
    assert [r.getMessage() for r in caplog.records] == [
        "Billing setting 'key' is stored unencrypted; re-save it"
    ]


@pytest.mark.parametrize("stored", ["enc:v9:x", "enc:", "enc:v2:not-a-token", "enc:v1:"])
def test_an_unknown_or_damaged_value_is_unreadable_never_plaintext(stored):
    assert is_sealed(stored)
    with pytest.raises(UnreadableError):
        make().decrypt(stored, "key")


@pytest.mark.parametrize("empty", ["", None])
def test_empty_stays_empty(empty):
    box = make()
    assert box.decrypt(empty, "key") == ""
    assert box.seal(empty) == ""
    assert box.reencrypt(empty, "key") is None


# --- rotation ----------------------------------------------------------------


@pytest.mark.parametrize("name", [PREVIOUS_ENV, ADDON_PREVIOUS_ENV])
@pytest.mark.parametrize("as_json", [False, True], ids=["bare", "json"])
def test_a_retired_secret_opens_both_formats(monkeypatch, name, as_json):
    v2 = make(secret="old-key").encrypt("two")
    monkeypatch.setenv(name, json.dumps(["other", "old-key"]) if as_json else "old-key")
    box = make()
    assert box.decrypt(v2, "key") == "two"
    assert box.decrypt(v1("one", "old-key"), "key") == "one"


@pytest.mark.parametrize("name", [PREVIOUS_ENV, ADDON_PREVIOUS_ENV])
def test_a_retired_secret_is_read_from_the_project_dotenv(tmp_path, name):
    stored = make(secret="old-key").encrypt("pw")
    (tmp_path / ".env").write_text(f"{name}=old-key\n", encoding="utf-8")
    assert make().decrypt(stored, "key") == "pw"


def test_an_apps_own_retired_secrets_count():
    stored = make(secret="old-key").encrypt("pw")
    box = make()
    app = app_with(SECRET, ("old-key",))
    box.attach(app)
    assert box.decrypt(stored, "key") == "pw"


def test_the_addon_variable_takes_a_bare_key_with_commas_and_spaces(monkeypatch):
    old = "  padded,old-key \t"
    stored = make(secret=old).encrypt("pw")
    monkeypatch.setenv(ADDON_PREVIOUS_ENV, old)
    assert make().decrypt(stored, "key") == "pw"


@pytest.mark.parametrize("name", [PREVIOUS_ENV, ADDON_PREVIOUS_ENV])
def test_a_malformed_variable_breaks_only_values_that_need_it(monkeypatch, name):
    old = make(secret="old-key").encrypt("pw")
    monkeypatch.setenv(name, '["leaky-old-key"')
    box = make()
    current = box.encrypt("now")
    assert box.decrypt(current, "key") == "now"
    assert box.reencrypt(current, "key") is None
    with pytest.raises(RuntimeError, match=name) as exc:
        box.decrypt(old, "key")
    assert "leaky-old-key" not in str(exc.value)


def test_reencrypt_moves_every_older_shape_to_the_current_key(monkeypatch):
    monkeypatch.setenv(PREVIOUS_ENV, "old-key")
    retired = make(secret="old-key").encrypt("pw")
    box = make()
    for stored in (retired, v1("pw"), v1("pw", "old-key"), "pw"):
        moved = box.reencrypt(stored, "key")
        assert moved is not None and moved.startswith(ENC_V2)
        assert Fernet(BILLING_KEY.encode()).decrypt(moved.removeprefix(ENC_V2).encode()) == b"pw"
        assert box.reencrypt(moved, "key") is None


def test_reencrypt_refuses_what_no_key_opens():
    with pytest.raises(UnreadableError):
        make().reencrypt(make(secret="lost").encrypt("pw"), "key")


# --- where the secret comes from ----------------------------------------------


def test_an_attached_app_is_read_live():
    box = make()
    app = app_with("first")
    box.attach(app)
    stored = box.encrypt("pw")
    app.state.sm.settings.secret_key = "second"
    with pytest.raises(UnreadableError):
        box.decrypt(stored, "key")


def test_the_host_settings_answer_before_the_services_are_there():
    box = make()
    app = FastAPI()
    app.state.host = SimpleNamespace(settings=SimpleNamespace(secret_key=SECRET))
    box.attach(app)
    assert box.current_secret() == SECRET


def test_a_discarded_app_is_not_kept_alive():
    box = make()
    app = app_with(SECRET)
    box.attach(app)
    assert box.has_provider
    del app
    gc.collect()
    assert not box.has_provider
    assert box.seal("legacy") == "legacy"


def test_a_live_app_without_a_secret_refuses_to_write_plaintext():
    box = make()
    app = app_with("")
    box.attach(app)
    with pytest.raises(RuntimeError, match="no secret_key"):
        box.seal("pw")


def test_seal_keeps_what_is_already_sealed():
    box = make()
    sealed = box.seal(" pw ")
    assert box.decrypt(sealed, "key") == "pw"
    assert box.seal(sealed) == sealed


def test_the_environment_is_used_only_when_asked_for(monkeypatch):
    monkeypatch.setenv("SM_SECRET_KEY", SECRET)
    strict, worker = make(), make(env_fallback=True)
    for box in (strict, worker):
        box.set_provider(None)
    with pytest.raises(RuntimeError, match="no secret_key"):
        strict.encrypt("pw")
    assert make().decrypt(worker.seal("pw"), "key") == "pw"


def test_the_env_fallback_reads_the_dotenv_and_never_the_default_placeholder(tmp_path):
    box = make(env_fallback=True)
    box.set_provider(None)
    with pytest.raises(RuntimeError, match="SM_SECRET_KEY is not set"):
        box.seal("pw")
    clear_env_cache()
    (tmp_path / ".env").write_text(f"SM_SECRET_KEY='{SECRET}'\n", encoding="utf-8")
    assert make().decrypt(box.seal("pw"), "key") == "pw"


def test_a_broken_retired_variable_in_the_dotenv_does_not_hide_the_secret(tmp_path):
    box = make(env_fallback=True)
    box.set_provider(None)
    (tmp_path / ".env").write_text(
        f'SM_SECRET_KEY="{SECRET}"  # current\n{PREVIOUS_ENV}=["x"\n', encoding="utf-8"
    )
    assert make().decrypt(box.seal("pw"), "key") == "pw"


def test_the_placeholder_as_a_retired_key_in_production_is_a_named_error(monkeypatch):
    monkeypatch.setenv("SM_ENVIRONMENT", "production")
    monkeypatch.setenv(PREVIOUS_ENV, "change-me-in-production")
    with pytest.raises(RuntimeError, match=PREVIOUS_ENV):
        previous_secrets()


def test_a_package_name_is_required():
    with pytest.raises(ValueError, match="package"):
        make(" ")


def test_a_whitespace_only_secret_counts_as_none(monkeypatch):
    monkeypatch.setenv("SM_SECRET_KEY", "   ")
    box = make(secret="  ", env_fallback=True)
    with pytest.raises(RuntimeError, match="SM_SECRET_KEY is not set"):
        box.encrypt("pw")
    with pytest.raises(RuntimeError, match="no secret_key"):
        make(secret="  ").encrypt("pw")
