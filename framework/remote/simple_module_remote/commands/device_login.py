"""RFC 8628 browser device-approval login flow for the project CLI."""

from __future__ import annotations

import socket
import time
import webbrowser
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urlsplit

import click

from simple_module_remote.commands.runtime import AppState, CliError
from simple_module_remote.config.credentials import validate_token
from simple_module_remote.config.environments import Environment, normalize_origin
from simple_module_remote.http.errors import REDIRECT_MIN, ApiError, exit_code_for
from simple_module_remote.output.sanitize import sanitize

__all__ = ["DEVICE_START_PATH", "DEVICE_TOKEN_PATH", "run_device_login"]

DEVICE_START_PATH = "/api/api_tokens/device/start"
DEVICE_TOKEN_PATH = "/api/api_tokens/device/token"
_DEFAULT_EXPIRES_IN = 600
_DEFAULT_INTERVAL = 5
_SLOW_DOWN_STEP = 5
_HTTP_OK = 200
_HTTP_BAD_REQUEST = 400
_HTTP_NOT_FOUND = 404
_HTTP_TOO_MANY = 429


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _open_browser(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def _validated_verification_uri(raw: object, env: Environment) -> str:
    """Refuse a verification URI that points outside *env*'s origin or uses a bad scheme."""
    if not isinstance(raw, str) or not raw.strip():
        raise CliError("device login failed: server returned an invalid verification_uri")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CliError("device login failed: server returned an unsafe verification_uri")
    try:
        origin = normalize_origin(raw)
    except Exception:
        raise CliError("device login failed: server returned an invalid verification_uri") from None
    if origin != env.origin:
        raise CliError(
            "device login failed: verification_uri origin does not match the environment URL"
        )
    return raw


def _parse_json_object(response: Any, what: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        raise CliError(
            f"{what}: server did not return JSON", exit_code_for(response.status_code)
        ) from None
    if not isinstance(data, dict):
        raise CliError(
            f"{what}: server did not return a JSON object", exit_code_for(response.status_code)
        )
    return data


def _start_device_flow(state: AppState, env: Environment, tenant: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "client_name": state.cli,
        "hostname": socket.gethostname() or "unknown",
    }
    if tenant:
        body["tenant"] = tenant
    try:
        with state.client(env, None) as client:
            resp = client.request("POST", DEVICE_START_PATH, json=body, follow=False)
    except ApiError as exc:
        if exc.status == 0:
            raise CliError(
                f"cannot reach {env.name} ({env.url}): {exc.message}", exit_code_for(0)
            ) from None
        raise CliError(f"device login failed: {exc.message}", exit_code_for(exc.status)) from None

    if resp.status_code == _HTTP_NOT_FOUND:
        raise CliError(
            f"{env.url} does not support browser login ({DEVICE_START_PATH} not found): "
            "use --token or --token-stdin instead",
            exit_code_for(_HTTP_NOT_FOUND),
        )
    if resp.status_code >= REDIRECT_MIN or resp.status_code != _HTTP_OK:
        raise CliError(
            f"device login failed: HTTP {resp.status_code}",
            exit_code_for(resp.status_code),
        )
    data = _parse_json_object(resp, "device login failed")
    device_code = data.get("device_code")
    user_code = data.get("user_code")
    if (
        not isinstance(device_code, str)
        or not device_code
        or not isinstance(user_code, str)
        or not user_code
    ):
        raise CliError("device login failed: incomplete response from server")
    verification_uri = _validated_verification_uri(data.get("verification_uri"), env)
    expires_in = data.get("expires_in", _DEFAULT_EXPIRES_IN)
    interval = data.get("interval", _DEFAULT_INTERVAL)
    return {
        "device_code": device_code,
        "user_code": user_code,
        "verification_uri": verification_uri,
        "expires_in": int(expires_in)
        if isinstance(expires_in, int) and expires_in > 0
        else _DEFAULT_EXPIRES_IN,
        "interval": int(interval)
        if isinstance(interval, int) and interval > 0
        else _DEFAULT_INTERVAL,
    }


def _poll_for_token(
    state: AppState,
    env: Environment,
    device_code: str,
    *,
    expires_in: int,
    interval: int,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> str:
    wait = sleep or _sleep
    deadline = monotonic() + expires_in
    wait_seconds = float(interval)
    with state.client(env, None) as client:
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise CliError("login code expired; run login again")
            wait(min(wait_seconds, remaining))
            try:
                resp = client.request(
                    "POST",
                    DEVICE_TOKEN_PATH,
                    json={"device_code": device_code},
                    follow=False,
                )
            except ApiError as exc:
                raise CliError(
                    f"device login failed while polling: {exc.message}",
                    exit_code_for(exc.status),
                ) from None

            if resp.status_code == _HTTP_OK:
                data = _parse_json_object(resp, "device login failed")
                token = data.get("access_token")
                if not isinstance(token, str) or not token:
                    raise CliError("device login failed: server did not return an access_token")
                with state.guard():
                    validate_token(token, source="the token returned by the server")
                return token

            if resp.status_code == _HTTP_TOO_MANY:
                wait_seconds += _SLOW_DOWN_STEP
                continue

            if resp.status_code == _HTTP_BAD_REQUEST:
                data = _parse_json_object(resp, "device login failed")
                err = data.get("error")
                if err == "authorization_pending":
                    continue
                if err == "slow_down":
                    server_interval = data.get("interval")
                    if isinstance(server_interval, int) and server_interval > wait_seconds:
                        wait_seconds = float(server_interval)
                    else:
                        wait_seconds += _SLOW_DOWN_STEP
                    continue
                if err == "access_denied":
                    raise CliError("login was denied in the browser")
                if err == "expired_token":
                    raise CliError("login code expired; run login again")
                desc = sanitize(str(data.get("error_description") or err or "unknown error"))
                raise CliError(f"device login failed: {desc}")

            raise CliError(
                f"device login failed: HTTP {resp.status_code}",
                exit_code_for(resp.status_code),
            )


def run_device_login(
    state: AppState,
    env: Environment,
    *,
    no_browser: bool = False,
) -> str:
    """Execute the RFC 8628 device flow and return the newly issued PAT."""
    started = _start_device_flow(state, env, state.tenant(env))
    user_code = sanitize(started["user_code"])
    query = urlencode({"code": started["user_code"]})
    open_url = f"{started['verification_uri']}?{query}"
    click.echo(f"verification code: {user_code}", err=True)
    click.echo(f"open in browser:   {sanitize(open_url)}", err=True)
    if not no_browser and not _open_browser(open_url):
        click.echo("could not open browser automatically; open the URL above", err=True)
    click.echo("waiting for approval in browser...", err=True)
    return _poll_for_token(
        state,
        env,
        started["device_code"],
        expires_in=started["expires_in"],
        interval=started["interval"],
    )
