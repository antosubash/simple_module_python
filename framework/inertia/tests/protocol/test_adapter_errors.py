from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from simple_module_inertia.protocol.errors import (
    InertiaVersionConflictException,
    inertia_request_validation_exception_handler,
    inertia_version_conflict_exception_handler,
)
from sqlmodel import SQLModel
from starlette.requests import Request


def _request(headers: dict[str, str], method: str = "POST") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": "/",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "app": FastAPI(),
        "session": {},
    }
    return Request(scope)


async def test_version_conflict_handler_returns_409_with_location() -> None:
    resp = await inertia_version_conflict_exception_handler(
        _request({}), InertiaVersionConflictException(url="http://h/admin/")
    )
    assert resp.status_code == 409
    assert resp.headers["X-Inertia-Location"] == "http://h/admin/"
    assert resp.headers["X-Inertia-Version"] == ""


async def test_validation_errors_are_flashed_and_redirected_back() -> None:
    req = _request({"X-Inertia": "true", "Referer": "/users/add"})
    exc = RequestValidationError([{"loc": ("body", "email"), "msg": "invalid"}])
    resp = await inertia_request_validation_exception_handler(req, exc)
    assert resp.status_code == 303
    assert resp.headers["location"] == "/users/add"
    assert req.session["_errors"] == {"email": "invalid"}


async def test_error_bag_scopes_the_flashed_errors() -> None:
    req = _request({"X-Inertia": "true", "X-Inertia-Error-Bag": "signup", "Referer": "/"})
    exc = RequestValidationError([{"loc": ("body", "email"), "msg": "taken"}])
    await inertia_request_validation_exception_handler(req, exc)
    assert req.session["_errors"] == {"signup": {"email": "taken"}}


async def test_non_inertia_validation_errors_keep_fastapis_422() -> None:
    req = _request({})
    exc = RequestValidationError([{"loc": ("body", "email"), "msg": "invalid"}])
    resp = await inertia_request_validation_exception_handler(req, exc)
    assert resp.status_code == 422


async def test_non_inertia_validation_errors_replace_surrogates() -> None:
    exc = RequestValidationError(
        [{"loc": ("body", "comment"), "msg": "invalid", "input": "bad\ud800"}]
    )
    resp = await inertia_request_validation_exception_handler(_request({}), exc)
    assert resp.status_code == 422
    assert json.loads(resp.body.decode("utf-8"))["detail"][0]["input"] == "bad�"


async def test_inertia_validation_flash_replaces_surrogate_keys_and_messages() -> None:
    req = _request({"X-Inertia": "true", "X-Inertia-Error-Bag": "form"})
    exc = RequestValidationError([{"loc": ("body", "field\ud800"), "msg": "bad\udfff"}])
    resp = await inertia_request_validation_exception_handler(req, exc)
    assert resp.status_code == 303
    assert req.session["_errors"] == {"form": {"field\\ud800": "bad�"}}


@pytest.mark.parametrize("bag", [None, "order"])
async def test_adapter_validation_keeps_first_message_for_union_and_list_fields(bag):
    class Order(SQLModel):
        quantity: int | bool
        tags: list[int]

    with pytest.raises(ValidationError) as caught:
        Order.model_validate({"quantity": "lots", "tags": ["x"]})
    errors = [{**error, "loc": ("body", *error["loc"])} for error in caught.value.errors()]
    headers = {"X-Inertia": "true"}
    if bag is not None:
        headers["X-Inertia-Error-Bag"] = bag
    req = _request(headers)
    await inertia_request_validation_exception_handler(req, RequestValidationError(errors))
    expected = {
        "quantity": "Input should be a valid integer, unable to parse string as an integer",
        "tags": "Input should be a valid integer, unable to parse string as an integer",
    }
    assert req.session["_errors"] == (expected if bag is None else {bag: expected})


def test_error_payload_sanitizer_keeps_surrogate_keys_distinct():
    import json

    from simple_module_inertia.protocol.validation import sanitize_error_payload

    raw = {chr(0xD800): "a" + chr(0xDC00), chr(0xDFFF): 1, "\ufffd": 2, "ok": ["x"]}
    payload = sanitize_error_payload(raw)

    assert set(payload) == {"\\ud800", "\\udfff", "�", "ok"}
    assert payload["\\ud800"] == "a�"
    json.dumps(payload, ensure_ascii=False).encode("utf-8")


def test_error_payload_sanitizer_replaces_non_finite_floats():
    # Strict JSON cannot encode an echoed NaN/Infinity input (#1364).
    import math

    from simple_module_inertia.protocol.validation import sanitize_error_payload

    payload = {"input": math.nan, "ctx": {"ge": -math.inf, "le": 1.5}, "list": [math.inf]}
    assert sanitize_error_payload(payload) == {
        "input": "NaN",
        "ctx": {"ge": "-Infinity", "le": 1.5},
        "list": ["Infinity"],
    }


@pytest.mark.parametrize(
    ("raw", "echoed"),
    [("NaN", "NaN"), ("Infinity", "Infinity"), ("-Infinity", "-Infinity"), ("1e999", "Infinity")],
)
@pytest.mark.parametrize("inertia", [False, True])
async def test_adapter_non_finite_validation_keeps_json_and_form_behavior(raw, echoed, inertia):
    req = _request({"X-Inertia": "true", "Referer": "/form"} if inertia else {})
    exc = RequestValidationError(
        [{"loc": ("body", "lon"), "msg": "out of range", "input": json.loads(raw)}]
    )
    resp = await inertia_request_validation_exception_handler(req, exc)
    if inertia:
        assert resp.status_code == 303
        assert resp.headers["location"] == "/form"
        assert req.session["_errors"] == {"lon": "out of range"}
    else:
        assert resp.status_code == 422
        assert json.loads(resp.body)["detail"][0]["input"] == echoed
