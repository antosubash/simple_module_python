"""Tests for SM012 settings-registration diagnostic (#1296)."""

from __future__ import annotations

from fastapi import FastAPI
from simple_module_core.access.file_access import (
    file_access_policies,
    register_file_access_policy,
)
from simple_module_core.modules.module import ModuleBase, ModuleMeta
from simple_module_hosting.config._settings_registration import (
    check_settings_registration,
    run_register_settings,
)


class _AllowAllPolicy:
    def filter(self, principal, action, stmt):
        return stmt

    def can(self, principal, action, obj):
        return True


def test_sm012_not_emitted_when_register_settings_registers_dotted_file_access_policy() -> None:
    class GuidesModule(ModuleBase):
        meta = ModuleMeta(name="Guides")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "guides.licence", _AllowAllPolicy(), publishable=False)

    app = FastAPI()
    mod = GuidesModule()
    mod.register_settings(app)

    assert check_settings_registration(app, [mod]) == []


def test_sm012_not_emitted_when_register_settings_registers_exact_file_access_policy() -> None:
    class GuidesModule(ModuleBase):
        meta = ModuleMeta(name="Guides")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "guides", _AllowAllPolicy())

    app = FastAPI()
    mod = GuidesModule()
    mod.register_settings(app)

    assert check_settings_registration(app, [mod]) == []


def test_sm012_emitted_for_noop_register_settings_even_when_other_module_registers_policy() -> None:
    class GuidesModule(ModuleBase):
        meta = ModuleMeta(name="Guides")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "guides.licence", _AllowAllPolicy())

    class EmptyModule(ModuleBase):
        meta = ModuleMeta(name="Empty")

        def register_settings(self, app: FastAPI) -> None:
            pass

    app = FastAPI()
    guides = GuidesModule()
    empty = EmptyModule()
    guides.register_settings(app)
    empty.register_settings(app)

    diagnostics = check_settings_registration(app, [guides, empty])
    assert [(d.code, d.module_name) for d in diagnostics] == [("SM012", "Empty")]


def test_sm012_emitted_when_registry_is_empty_or_only_similar_prefix_registered() -> None:
    class GuidesExtraModule(ModuleBase):
        __module__ = "guides_extra.module"
        meta = ModuleMeta(name="GuidesExtra")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "guides_extra.doc", _AllowAllPolicy())

    class GuidesModule(ModuleBase):
        __module__ = "guides.module"
        meta = ModuleMeta(name="Guides")

        def register_settings(self, app: FastAPI) -> None:
            file_access_policies(app)

    app = FastAPI()
    extra = GuidesExtraModule()
    guides = GuidesModule()
    extra.register_settings(app)
    guides.register_settings(app)

    diagnostics = check_settings_registration(app, [extra, guides])
    assert [(d.code, d.module_name) for d in diagnostics] == [("SM012", "Guides")]


def test_sm012_tracks_per_module_policy_registration_for_arbitrary_tags_and_siblings() -> None:
    class GuidesModule(ModuleBase):
        __module__ = "host.guides"
        meta = ModuleMeta(name="Guides")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "licences", _AllowAllPolicy(), publishable=False)

    class SharedPackageSiblingModule(ModuleBase):
        __module__ = "host.sibling"
        meta = ModuleMeta(name="Sibling")

        def register_settings(self, app: FastAPI) -> None:
            register_file_access_policy(app, "host.licence", _AllowAllPolicy())

    class EmptySiblingModule(ModuleBase):
        __module__ = "host.empty"
        meta = ModuleMeta(name="Empty")

        def register_settings(self, app: FastAPI) -> None:
            pass

    app = FastAPI()
    modules = [GuidesModule(), SharedPackageSiblingModule(), EmptySiblingModule()]
    run_register_settings(app, modules)

    diagnostics = check_settings_registration(app, modules)
    assert [(d.code, d.module_name) for d in diagnostics] == [("SM012", "Empty")]


def test_sm012_not_emitted_for_a_module_that_only_adds_settings_definitions() -> None:
    """A module that only declares keys in the Settings registry has no state of its own."""

    class _Definition:
        def __init__(self, key: str) -> None:
            self.key = key

    class _Registry:
        def __init__(self) -> None:
            self.all_definitions: list[_Definition] = []

        def add(self, definition: _Definition) -> None:
            self.all_definitions.append(definition)

    class DealsModule(ModuleBase):
        __module__ = "host.deals"
        meta = ModuleMeta(name="Deals")

        def register_settings(self, app: FastAPI) -> None:
            app.state.settings.registry.add(_Definition("deals.stage_limit"))

    class EmptyModule(ModuleBase):
        __module__ = "host.empty"
        meta = ModuleMeta(name="Empty")

        def register_settings(self, app: FastAPI) -> None:
            pass

    app = FastAPI()
    app.state.settings = type("_S", (), {"registry": _Registry()})()
    modules = [DealsModule(), EmptyModule()]
    run_register_settings(app, modules)

    diagnostics = check_settings_registration(app, modules)
    assert [(d.code, d.module_name) for d in diagnostics] == [("SM012", "Empty")]
