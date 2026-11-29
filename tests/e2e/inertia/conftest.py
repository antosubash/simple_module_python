"""Fixtures for the Inertia fixture-page browser tests in this directory.

They drive the development-only pages under ``/__e2e/inertia``
(``host/e2e_inertia``). ``page`` is overridden here, so only tests in this
directory get it: signed in through one API login per session, failing the
test on any console error or uncaught page error. The rest of the e2e suite
keeps pytest-playwright's plain ``page``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import BrowserContext, Page

PREFIX = "/__e2e/inertia"


def _noise(text: str, allow_resource: bool) -> bool:
    # Browser-generated line for any 4xx/5xx subresource or navigation; only
    # tests that deliberately provoke those opt in.
    if allow_resource and "Failed to load resource" in text:
        return True
    # React DevTools hint printed by the dev build; not an application error.
    return "Download the React DevTools" in text


@pytest.fixture
def inertia_context(
    new_context: Callable[..., BrowserContext], auth_storage_state: str
) -> BrowserContext:
    return new_context(
        storage_state=Path(auth_storage_state),
        viewport={"width": 1280, "height": 720},
    )


@pytest.fixture
def page(inertia_context: BrowserContext, request: pytest.FixtureRequest) -> Iterator[Page]:
    """Signed-in page that fails the test on any console error or page error."""
    pg = inertia_context.new_page()
    allow_resource = request.node.get_closest_marker("allow_resource_errors") is not None
    problems: list[str] = []
    pg.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    pg.on(
        "console",
        lambda m: (
            m.type == "error"
            and not _noise(m.text, allow_resource)
            and problems.append(f"console.error: {m.text}")
        ),
    )
    yield pg
    pg.close()
    assert not problems, "browser errors:\n" + "\n".join(problems)


@pytest.fixture(autouse=True)
def reset_probes(inertia_context: BrowserContext) -> None:
    assert inertia_context.request.post(f"{PREFIX}/_probes/reset").ok


@pytest.fixture
def probes(inertia_context: BrowserContext) -> Callable[[], dict[str, int]]:
    def read() -> dict[str, int]:
        return json.loads(inertia_context.request.get(f"{PREFIX}/_probes").text())

    return read


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "allow_resource_errors: tolerate 'Failed to load resource' console errors "
        "(tests/e2e/inertia only)",
    )
