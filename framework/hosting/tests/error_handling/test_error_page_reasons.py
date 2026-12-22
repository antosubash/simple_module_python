"""System messages reach a browser as page copy, and API clients as text."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import Depends, Form, HTTPException
from simple_module_core.runtime.signed_urls import SignedUrlErrorCode
from simple_module_core.web.rate_limit import RATE_LIMITED_DETAIL
from simple_module_hosting.auth.signed_url_denied import SignedUrlDenied
from simple_module_hosting.auth.signed_urls import RequiresSignedUrl, build_temporary_signed_url
from simple_module_test import inertia_page
from starlette.responses import JSONResponse

_INERTIA = {"X-Inertia": "true"}
_PATH = "/__test/cancel"


@pytest.fixture
def signed(app):
    async def cancel() -> dict[str, bool]:
        return {"ok": True}

    app.router.add_api_route(
        _PATH, cancel, dependencies=[Depends(RequiresSignedUrl("t.cancel"))], methods=["GET"]
    )
    app.state.public_routes.add_prefix(_PATH, methods={"GET"})
    return app


def _url(app, **kwargs) -> str:
    return build_temporary_signed_url(_PATH, purpose="t.cancel", app=app, **kwargs)


async def test_expired_and_broken_links_have_their_own_reason(signed, client) -> None:
    from simple_module_core.runtime.datetimes import utcnow

    old = _url(signed, expires_in=timedelta(minutes=1), now=utcnow() - timedelta(hours=1))
    for url, reason in (
        (old, "link_expired"),
        (f"{old}x", "link_invalid"),
        (_PATH, "link_invalid"),
    ):
        response = await client.get(url, headers=_INERTIA)
        page = inertia_page(response)
        assert response.status_code == 403
        assert (page.component, page.props["reason"], page.props["message"]) == (
            "Error",
            reason,
            "",
        )
        assert response.headers["referrer-policy"] == "no-referrer"
    api = await client.get(old, headers={"Accept": "application/json"})
    assert api.json() == {"detail": "Signed URL has expired"}


async def test_a_module_can_answer_a_refused_link_itself(signed, client) -> None:
    async def offer_new_link(_request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, SignedUrlDenied)
        return JSONResponse({"code": exc.code}, status_code=410)

    signed.add_exception_handler(SignedUrlDenied, offer_new_link)
    signed.middleware_stack = None
    response = await client.get(_PATH)
    assert (response.status_code, response.json()) == (
        410,
        {"code": SignedUrlErrorCode.MISSING_SIGNATURE},
    )


async def test_a_page_that_cannot_render_still_names_the_error(signed, client, monkeypatch) -> None:
    def broken(*_args):
        raise RuntimeError("no page")

    monkeypatch.setattr(signed.state, "inertia_dependency", broken)
    response = await client.get(_PATH, headers=_INERTIA)
    assert (response.status_code, response.json()) == (403, {"detail": "Forbidden"})


def test_require_origin_refuses_a_relative_link(app) -> None:
    assert _url(app, expires_in=60).startswith(_PATH)
    with pytest.raises(RuntimeError, match="SM_PUBLIC_BASE_URL"):
        _url(app, expires_in=60, require_origin=True)
    url = _url(app, expires_in=60, require_origin=True, origin="https://a.example")
    assert url.startswith(f"https://a.example{_PATH}?")


@pytest.mark.parametrize(
    ("retry", "expected"), [("42", 42), ("Wed, 21 Oct 2026 07:28:00 GMT", None)]
)
async def test_rate_limit_page_gets_the_wait_not_the_english_text(
    app, client, retry, expected
) -> None:
    async def limited() -> None:
        raise HTTPException(429, detail=RATE_LIMITED_DETAIL, headers={"Retry-After": retry})

    app.router.add_api_route("/__test/limited", limited, methods=["GET"])
    app.state.public_routes.add_exact("/__test/limited", methods={"GET"})
    page = inertia_page(await client.get("/__test/limited", headers=_INERTIA))
    assert (page.props["message"], page.props["retry_after"]) == ("", expected)
    api = await client.get("/__test/limited", headers={"Accept": "application/json"})
    assert api.json() == {"detail": RATE_LIMITED_DETAIL}


async def test_a_too_large_form_gets_the_page_copy_not_the_english_text(app, client) -> None:
    async def form_view(name: str = Form(...)) -> dict[str, str]:
        return {"name": name}

    app.router.add_api_route("/__test/form", form_view, methods=["POST"])
    app.state.public_routes.add_exact("/__test/form")
    body = {"name": "x" * (10 * 1024 * 1024 + 1)}
    headers = {**_INERTIA, "Accept": "text/html"}
    response = await client.post("/__test/form", data=body, headers=headers)
    assert response.status_code == 413
    assert inertia_page(response).props["message"] == ""
