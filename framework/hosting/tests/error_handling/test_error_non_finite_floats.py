"""A non-finite float echoed in a validation error still answers 422 (#1364)."""

import math

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from simple_module_hosting.error_handling._error_handlers import request_validation_error_handler
from simple_module_inertia.protocol.validation import sanitize_error_payload


class _Point(BaseModel):
    lon: float = Field(ge=-180, le=180)


@pytest.fixture
async def client():
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)

    @app.post("/point")
    async def point(body: _Point):
        return {}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


@pytest.mark.parametrize(
    ("raw", "echoed"),
    [("NaN", "NaN"), ("Infinity", "Infinity"), ("-Infinity", "-Infinity"), ("1e999", "Infinity")],
)
async def test_non_finite_input_returns_422(client, raw, echoed):
    resp = await client.post(
        "/point",
        content=f'{{"lon": {raw}}}',
        headers={"content-type": "application/json", "accept": "application/json"},
    )
    assert resp.status_code == 422, resp.text
    [error] = resp.json()["detail"]
    assert error["loc"] == ["body", "lon"]
    assert error["input"] == echoed


def test_sanitizer_replaces_non_finite_floats_everywhere():
    payload = {"input": math.nan, "ctx": {"ge": -math.inf, "le": 1.5}, "list": [math.inf]}
    assert sanitize_error_payload(payload) == {
        "input": "NaN",
        "ctx": {"ge": "-Infinity", "le": 1.5},
        "list": ["Infinity"],
    }
