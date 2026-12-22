"""SM040 (unknown permission key) and SM042 (mutating route behind a read permission)."""

from enum import StrEnum

from fastapi import APIRouter, Depends, FastAPI
from simple_module_core.access.permissions import PermissionRegistry
from simple_module_core.diagnostics import DiagnosticLevel
from simple_module_core.web.menu import MenuItem, MenuRegistry
from simple_module_hosting.auth.permissions import RequiresPermission
from simple_module_hosting.auth.token_guard import GATE_SESSION, mark_token_gate
from simple_module_hosting.pipeline._permission_checks import (
    check_unknown_permissions,
    check_write_behind_read,
)


def _registry(*keys: str) -> PermissionRegistry:
    registry = PermissionRegistry()
    for key in keys:
        registry.add(key)
    return registry


def _app() -> tuple[FastAPI, APIRouter]:
    app = FastAPI()
    router = APIRouter(prefix="/api/contacts")
    return app, router


def test_typo_in_a_route_permission_names_the_route_and_the_close_key():
    app, router = _app()

    @router.post("/import", dependencies=[Depends(RequiresPermission("contacts.imprt"))])
    async def import_contacts() -> None: ...

    app.include_router(router)

    [found] = check_unknown_permissions(
        app, _registry("contacts.import", "contacts.view"), MenuRegistry()
    )

    assert found.code == "SM040"
    assert found.level == DiagnosticLevel.WARNING
    assert "POST /api/contacts/import" in found.message
    assert "'contacts.imprt'" in found.message
    assert "did you mean 'contacts.import'?" in found.message
    assert "Change it to 'contacts.import'" in found.suggestion


def test_registered_alternatives_and_wildcards_are_clean():
    app, router = _app()

    @router.get("/", dependencies=[Depends(RequiresPermission("contacts.view", "contacts.admin"))])
    async def browse() -> None: ...

    app.include_router(router)

    assert not check_unknown_permissions(
        app, _registry("contacts.view", "contacts.admin"), MenuRegistry()
    )


def test_a_key_in_a_runtime_source_group_is_never_flagged():
    app, router = _app()

    @router.get("/", dependencies=[Depends(RequiresPermission("files.folder-42.read"))])
    async def browse() -> None: ...

    app.include_router(router)
    registry = _registry("contacts.view")
    registry.add_source("files", list)  # keys appear after boot

    assert not check_unknown_permissions(app, registry, MenuRegistry())


def test_include_level_gate_is_checked_too():
    app = FastAPI()
    router = APIRouter()

    @router.get("/ping")
    async def ping() -> None: ...

    app.include_router(
        router, prefix="/api/x", dependencies=[Depends(RequiresPermission("x.veiw"))]
    )

    [found] = check_unknown_permissions(app, _registry("x.view"), MenuRegistry())

    assert "x.veiw" in found.message


def test_menu_entry_permission_typo_is_reported():
    menu = MenuRegistry()
    menu.add(MenuItem("Contacts", "/contacts", permissions=["contacts.vew"]))

    [found] = check_unknown_permissions(FastAPI(), _registry("contacts.view"), menu)

    assert "Menu entry 'Contacts'" in found.message
    assert "did you mean 'contacts.view'?" in found.message


def test_one_finding_per_key_even_with_many_routes():
    app, router = _app()
    for name in ("a", "b", "c", "d"):
        router.get(f"/{name}", dependencies=[Depends(RequiresPermission("zzz.nope"))])(lambda: None)
    app.include_router(router)

    found = check_unknown_permissions(app, _registry("contacts.view"), MenuRegistry())

    assert len(found) == 1
    assert "and 1 more" in found[0].message
    assert "did you mean" not in found[0].message


def _write_routes(*gates: tuple[str, str, tuple[str, ...]]) -> FastAPI:
    app, router = _app()
    for method, path, keys in gates:
        router.add_api_route(
            path,
            lambda: None,
            methods=[method],
            dependencies=[Depends(RequiresPermission(*keys))],
        )
    app.include_router(router)
    return app


def test_delete_behind_view_is_warned_with_the_write_permission_hint():
    app = _write_routes(("DELETE", "/{id}", ("comments.view",)))

    [found] = check_write_behind_read(app)

    assert found.code == "SM042"
    assert found.level == DiagnosticLevel.WARNING
    assert "DELETE /api/contacts/{id}" in found.message
    assert "'comments.view'" in found.message
    assert "write permission" in found.suggestion


def test_post_put_patch_behind_read_are_all_warned():
    app = _write_routes(
        ("POST", "/a", ("x.read",)),
        ("PUT", "/b", ("x.view",)),
        ("PATCH", "/c", ("x.view", "x.read")),
    )

    assert len(check_write_behind_read(app)) == 3


def test_reads_write_permissions_and_mixed_alternatives_are_clean():
    app = _write_routes(
        ("GET", "/a", ("x.view",)),
        ("POST", "/b", ("x.create",)),
        ("DELETE", "/c", ("x.view", "x.delete")),  # any-of: one alternative is a write key
    )

    assert not check_write_behind_read(app)


def test_a_write_gate_stacked_on_a_read_gate_is_clean():
    app, router = _app()

    @router.post(
        "/",
        dependencies=[Depends(RequiresPermission("x.view")), Depends(RequiresPermission("x.edit"))],
    )
    async def create() -> None: ...

    app.include_router(router)

    assert not check_write_behind_read(app)


def test_non_api_routes_are_not_checked():
    app = FastAPI()

    @app.post("/contacts/search", dependencies=[Depends(RequiresPermission("x.view"))])
    async def search() -> None: ...

    assert not check_write_behind_read(app)


def test_one_finding_per_read_key_lists_the_first_routes():
    app = _write_routes(*[("POST", f"/{name}", ("x.view",)) for name in "abcde"])

    [found] = check_write_behind_read(app)

    assert "POST /api/contacts/a" in found.message
    assert "and 2 more" in found.message


def test_a_post_that_only_reads_is_clean_but_other_methods_are_not():
    app = _write_routes(
        ("POST", "/search", ("x.view",)),
        ("POST", "/segments/preview/", ("x.view",)),
        ("DELETE", "/search", ("x.view",)),
    )

    [found] = check_write_behind_read(app)

    assert "DELETE /api/contacts/search" in found.message
    assert "POST" not in found.message


def test_a_route_that_refuses_tokens_is_clean():
    app, router = _app()

    def session_only() -> None: ...

    mark_token_gate(session_only, GATE_SESSION)
    router.delete(
        "/{id}", dependencies=[Depends(RequiresPermission("x.view")), Depends(session_only)]
    )(lambda id: None)
    app.include_router(router)

    assert not check_write_behind_read(app)


def test_messages_show_the_key_of_a_catalogue_member_not_its_enum_name():
    class Keys(StrEnum):
        VIEW = "contacts.view"
        IMPORT = "contacts.import"

    app, router = _app()
    router.delete("/{item_id}", dependencies=[Depends(RequiresPermission(Keys.VIEW))])(
        lambda item_id: None
    )
    router.get("/x", dependencies=[Depends(RequiresPermission("contacts.imprt"))])(lambda: None)
    app.include_router(router)
    registry = _registry(Keys.VIEW, Keys.IMPORT)

    [unknown] = check_unknown_permissions(app, registry, MenuRegistry())
    [write] = check_write_behind_read(app)
    assert "did you mean 'contacts.import'?" in unknown.message
    assert "'contacts.view'" in write.message
    assert "<" not in unknown.message + write.message
