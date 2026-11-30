"""The request-scoped facade. Thin: each stage lives in its own module."""

from __future__ import annotations

from typing import Any, cast

from fastapi import Request
from jinja2.utils import htmlsafe_json_dumps
from pydantic import BaseModel
from starlette.responses import RedirectResponse, Response

from simple_module_inertia.assets.head import HEAD_PROP, Head, SiteInfo, head_tags
from simple_module_inertia.assets.manifest import entry_assets
from simple_module_inertia.assets.templating import InertiaContext
from simple_module_inertia.protocol.config import InertiaConfig, resolved_version
from simple_module_inertia.protocol.errors import InertiaVersionConflictException
from simple_module_inertia.protocol.request import InertiaRequest
from simple_module_inertia.protocol.response import (
    InertiaResponse,
    back_url,
    fragment_redirect,
    json_response,
    location,
    redirect,
)
from simple_module_inertia.rendering._json_snapshot import dumps
from simple_module_inertia.rendering.page import build_page, encode_page, to_relative_url
from simple_module_inertia.rendering.resolve import resolve_props


class Inertia:
    def __init__(self, request: Request, config: InertiaConfig, client: Any = None) -> None:
        self._request = request
        self._config = config
        self._client = client  # kept for signature compatibility; SSR is not implemented
        self._req = InertiaRequest.from_headers(request.headers, request.method)
        self._version = resolved_version(config)
        self._shared: dict[str, Any] = {}
        self._encrypt_history: bool | None = None
        self._clear_history = False
        self._preserve_fragment = False
        if self._is_stale():
            target = to_relative_url(str(request.url))
            raise InertiaVersionConflictException(url=target, version=self._version)

    # -- request state ----------------------------------------------------

    def _is_stale(self) -> bool:
        """Only a GET is rejected; the client re-submits mutations itself."""
        return (
            self._req.is_inertia
            and self._req.method == "GET"
            and (self._req.version or "") != self._version
        )

    def share(self, **props: Any) -> None:
        self._shared.update(props)

    def flash(self, message: str, category: str) -> None:
        if not self._config.use_flash_messages:
            raise NotImplementedError("Flash messages are not enabled")
        self._request.session.setdefault("_messages", []).append(
            {"message": message, "category": category}
        )

    def encrypt_history(self, enabled: bool = True) -> Inertia:
        self._encrypt_history = enabled
        return self

    def clear_history(self) -> Inertia:
        self._clear_history = True
        return self

    def preserve_fragment(self) -> Inertia:
        self._preserve_fragment = True
        return self

    # -- redirects --------------------------------------------------------

    def redirect(self, url: str) -> RedirectResponse:
        return redirect(url, method=self._request.method)

    def back(self) -> RedirectResponse:
        return self.redirect(back_url(self._request))

    @staticmethod
    def location(url: str) -> Response:
        return location(url)

    @staticmethod
    def redirect_with_fragment(url: str) -> Response:
        return fragment_redirect(url)

    # -- render -----------------------------------------------------------

    def _pop_session(self, key: str, default: Any) -> Any:
        if "session" not in self._request.scope:
            return default
        session = self._request.session
        return session.pop(key) if key in session else default

    async def render(
        self,
        component: str,
        props: dict[str, Any] | BaseModel | None = None,
        head: Head | None = None,
        *,
        encrypt_history: bool | None = None,
    ) -> InertiaResponse:
        page_props: dict[str, Any] = (
            props.model_dump() if isinstance(props, BaseModel) else dict(props or {})
        )
        if self._config.use_flash_messages:
            page_props[self._config.flash_message_key] = self._pop_session("_messages", [])
        errors = self._pop_session("_errors", {}) if self._config.use_flash_errors else {}
        # ``errors`` is the protocol's always-prop; keep the configured key
        # pointing at the same dict so a custom flash_error_key still works.
        if self._config.flash_error_key != "errors":
            page_props[self._config.flash_error_key] = errors

        tags: list[str] = []
        if head is not None:
            site = self._config.site(self._request) if self._config.site else SiteInfo()
            tags = head_tags(head, site)
            page_props[HEAD_PROP] = tags

        resolved = await resolve_props(page_props, self._shared, component, self._req)
        if encrypt_history is not None:
            should_encrypt = encrypt_history
        elif self._encrypt_history is not None:
            should_encrypt = self._encrypt_history
        else:
            should_encrypt = self._config.encrypt_history
        page = build_page(
            component=component,
            resolved=resolved,
            url=str(self._request.url),
            version=self._version,
            errors=errors,
            encrypt_history=should_encrypt,
            clear_history=self._clear_history,
            preserve_fragment=self._preserve_fragment,
        )
        if self._req.is_inertia:
            return json_response(page)
        return self._render_html(page, tags, head is not None and bool(head.title))

    def _render_html(
        self, page: dict[str, Any], tags: list[str], has_title: bool
    ) -> InertiaResponse:
        files = entry_assets(self._config)
        # encode_page yields a JSON-safe dict; htmlsafe_json_dumps serialises it
        # exactly once with HTML-safe escaping. Passing a pre-dumped string here
        # would double-encode the page object into a quoted JSON literal.
        page_json = htmlsafe_json_dumps(encode_page(page), dumps=dumps)
        context = {
            "inertia": InertiaContext(
                environment=self._config.environment,
                dev_url=self._config.dev_url,
                is_ssr=False,
                data=cast(str, page_json),
                js=files.js,
                css=files.css,
                head_tags=tags,
                has_head_title=has_title,
            ),
            **self._config.extra_template_context,
        }
        return self._config.templates.TemplateResponse(
            name=self._config.root_template_filename, request=self._request, context=context
        )
