"""Form errors use end-user wording in the visitor's language."""

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest
import simple_module_hosting
from fastapi import FastAPI, Request
from pydantic import BaseModel, Field, ValidationError, model_validator
from simple_module_core.localization.i18n import I18nRegistry
from simple_module_hosting.error_handling.validation_messages import _KEYS, validation_message
from simple_module_hosting.frontend.inertia_utils import validation_errors_to_dict

LOCALES = Path(simple_module_hosting.__file__).parent / "ui_locales"
DE = json.loads((LOCALES / "de.json").read_text(encoding="utf-8"))["validation"]


def _german(key: str, **params: object) -> str:
    return DE[key.removeprefix("ui.validation.")].format_map(params)


class Deal(BaseModel):
    name: str = Field(min_length=1, max_length=5)
    contact_id: int
    amount: int = Field(default=0, ge=0)
    tags: list[str] = Field(default=["a", "b"], min_length=1)
    stage: Literal["new", "open", "won"] = "new"

    @model_validator(mode="after")
    def _won_needs_amount(self) -> "Deal":
        if self.name == "won" and not self.amount:
            raise ValueError("a won deal needs an amount")
        return self


def _errors(**data: object) -> list:
    with pytest.raises(ValidationError) as caught:
        Deal.model_validate(data)
    return caught.value.errors()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"name": "", "contact_id": 1}, DE["required"]),
        ({"name": "a", "contact_id": ""}, DE["required"]),
        ({"name": "a", "contact_id": None}, DE["required"]),
        ({"name": "a"}, DE["required"]),
        ({"name": "a", "contact_id": "x"}, DE["integer"]),
        ({"name": "toolong", "contact_id": 1}, "Verwenden Sie höchstens 5 Zeichen."),
        ({"name": "a", "contact_id": 1, "amount": -1}, "Muss mindestens 0 sein."),
        ({"name": "a", "contact_id": 1, "tags": []}, DE["required"]),
        (
            {"name": "a", "contact_id": 1, "stage": "x"},
            "Wählen Sie einen dieser Werte: 'new', 'open', 'won'.",
        ),
        ({"name": "won", "contact_id": 1}, "a won deal needs an amount"),
    ],
)
def test_message_is_translated(data, expected):
    assert [validation_message(e, _german) for e in _errors(**data)] == [expected]


def test_email_message_is_translated():
    error = {
        "type": "value_error",
        "msg": "value is not a valid email address: An email address must have an @-sign.",
    }
    assert validation_message(error, _german) == DE["email"]


def test_empty_email_is_required_not_malformed():
    error = {
        "type": "value_error",
        "msg": "value is not a valid email address: An email address cannot be empty.",
        "input": "",
    }
    assert validation_message(error, _german) == DE["required"]


def test_missing_catalog_key_keeps_pydantics_text():
    error = {"type": "missing", "msg": "Field required"}
    assert validation_message(error, lambda key, **_: key) == "Field required"


def test_without_a_request_only_the_prefix_goes():
    with pytest.raises(ValidationError) as caught:
        Deal.model_validate({"name": "won", "contact_id": 1})
    assert validation_errors_to_dict(caught.value) == {"general": "a won deal needs an amount"}


def test_errors_use_the_locale_of_the_request():
    registry = I18nRegistry(default_locale="en", supported_locales=["en", "de"])
    registry.add_source("ui", LOCALES)
    registry.load()
    app = FastAPI()
    app.state.sm = SimpleNamespace(
        i18n_registry=registry, settings=SimpleNamespace(i18n_default_locale="en")
    )
    request = Request({"type": "http", "app": app, "state": {"locale": "de"}})
    with pytest.raises(ValidationError) as caught:
        Deal.model_validate({"name": "", "contact_id": "x"})
    assert validation_errors_to_dict(caught.value, request) == {
        "name": DE["required"],
        "contact_id": DE["integer"],
    }


@pytest.mark.parametrize("locale", ["en", "de", "es"])
def test_every_mapped_key_exists_in_every_language(locale):
    catalog = json.loads((LOCALES / f"{locale}.json").read_text(encoding="utf-8"))["validation"]
    assert {key for key, _ in _KEYS.values()} | {"email"} <= set(catalog)


def test_python_and_browser_type_tables_agree():
    """`validation-messages.ts` maps the same types to the same keys and context."""
    source = next(
        parent / "packages/ui/src/lib/validation-messages.ts"
        for parent in Path(__file__).parents
        if (parent / "packages/ui/src/lib/validation-messages.ts").is_file()
    ).read_text(encoding="utf-8")
    pairs = re.findall(r"^\s+(\w+): \[k\.(\w+)(?:, '(\w+)')?\],$", source, re.MULTILINE)
    assert {kind: (key, context or None) for kind, key, context in pairs} == _KEYS
