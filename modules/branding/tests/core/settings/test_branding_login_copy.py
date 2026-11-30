"""Admin-configurable login page heading and tagline (#1340)."""

from __future__ import annotations

import pytest
from branding.contracts.schemas import BrandingUpdate
from branding.core.constants import MAX_LOGIN_HEADING_LEN, MAX_LOGIN_TAGLINE_LEN
from branding.core.settings import BrandingSettings
from branding.web.shared_props import branding_payload
from httpx import AsyncClient
from pydantic import ValidationError

_HEADING = "Welcome to Earth Observation"
_TAGLINE = "Sign in with your institutional account to label satellite scenes."


class TestSettings:
    def test_unset_is_blank_so_login_page_defaults_stand(self) -> None:
        settings = BrandingSettings()
        assert settings.login_heading == ""
        assert settings.login_tagline == ""

    def test_values_are_trimmed(self) -> None:
        settings = BrandingSettings(
            login_heading=f"  {_HEADING}  ",
            login_tagline=f"  {_TAGLINE}  ",
        )
        assert settings.login_heading == _HEADING
        assert settings.login_tagline == _TAGLINE

    def test_too_long_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at most"):
            BrandingSettings(login_heading="x" * (MAX_LOGIN_HEADING_LEN + 1))
        with pytest.raises(ValidationError, match="at most"):
            BrandingSettings(login_tagline="x" * (MAX_LOGIN_TAGLINE_LEN + 1))

    def test_control_characters_are_rejected(self) -> None:
        with pytest.raises(ValidationError, match="control characters"):
            BrandingSettings(login_heading="Welcome\nBack")
        with pytest.raises(ValidationError, match="control characters"):
            BrandingSettings(login_tagline="Line 1\rLine 2")


class TestUpdateDto:
    def test_accepts_trims_and_clears(self) -> None:
        dto = BrandingUpdate(login_heading=f" {_HEADING} ", login_tagline=f" {_TAGLINE} ")
        assert dto.login_heading == _HEADING
        assert dto.login_tagline == _TAGLINE
        cleared = BrandingUpdate(login_heading="", login_tagline="")
        assert cleared.login_heading == ""
        assert cleared.login_tagline == ""

    def test_too_long_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at most"):
            BrandingUpdate(login_heading="x" * (MAX_LOGIN_HEADING_LEN + 1))
        with pytest.raises(ValidationError, match="at most"):
            BrandingUpdate(login_tagline="x" * (MAX_LOGIN_TAGLINE_LEN + 1))


class TestSharedProp:
    def test_unset_is_none_so_frontend_falls_back(self) -> None:
        payload = branding_payload(BrandingSettings())
        assert payload["loginHeading"] is None
        assert payload["loginTagline"] is None

    def test_set_values_reach_frontend(self) -> None:
        payload = branding_payload(BrandingSettings(login_heading=_HEADING, login_tagline=_TAGLINE))
        assert payload["loginHeading"] == _HEADING
        assert payload["loginTagline"] == _TAGLINE


class TestApi:
    async def test_put_round_trips_and_clears_login_copy(
        self, app, authenticated_client: AsyncClient
    ) -> None:
        resp = await authenticated_client.put(
            "/api/branding/",
            json={"login_heading": _HEADING, "login_tagline": _TAGLINE},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["login_heading"] == _HEADING
        assert resp.json()["login_tagline"] == _TAGLINE
        assert app.state.branding.settings.login_heading == _HEADING
        assert app.state.branding.settings.login_tagline == _TAGLINE

        cleared = await authenticated_client.put(
            "/api/branding/",
            json={"login_heading": "", "login_tagline": ""},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["login_heading"] == ""
        assert cleared.json()["login_tagline"] == ""
        assert app.state.branding.settings.login_heading == ""
        assert app.state.branding.settings.login_tagline == ""

    async def test_over_long_values_return_422(self, authenticated_client: AsyncClient) -> None:
        resp = await authenticated_client.put(
            "/api/branding/",
            json={"login_heading": "x" * (MAX_LOGIN_HEADING_LEN + 1)},
        )
        assert resp.status_code == 422, resp.text
