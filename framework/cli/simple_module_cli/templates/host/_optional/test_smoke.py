"""Smoke test shipped by `smpy new`: the app builds with its installed modules.

`settings` comes from the `simple_module_test` plugin. The app is built but not
started, so this passes before a sign-in provider is configured; use the plugin's
`app` fixture for tests that need a running app. Add your own tests next to this
file and run them with `make test`.
"""

from simple_module_hosting import create_app


def test_app_builds_with_its_modules(settings):
    assert create_app(settings).state.sm.modules
