"""Non-finite validation inputs preserve JSON and Inertia form errors (#1364)."""

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from simple_module_hosting.error_handling._error_handlers import request_validation_error_handler
from starlette.middleware.sessions import SessionMiddleware


class _Point(BaseModel):
    lon: float = Field(ge=-180, le=180)


@pytest.fixture
async def client():
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test")
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)

    @app.post("/point")
    async def point(body: _Point):
        return {}

    @app.get("/form")
    async def form(request: Request):
        return request.session.pop("_errors", {})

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


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", "1e999"])
async def test_non_finite_inertia_input_redirects_with_field_error(client, raw):
    resp = await client.post(
        "/point",
        content=f'{{"lon": {raw}}}',
        headers={
            "Content-Type": "application/json",
            "X-Inertia": "true",
            "Referer": "http://test/form",
        },
    )
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"] == "/form"
    page = await client.get(resp.headers["location"])
    assert page.status_code == 200
    bound = "greater than or equal to -180" if raw == "-Infinity" else "less than or equal to 180"
    assert page.json() == {"lon": f"Input should be {bound}"}
