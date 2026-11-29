"""Doctor warns when no configured origin or request allowlist can supply links."""

import asyncio

import pytest
from simple_module_core import ModuleBase, ModuleMeta
from simple_module_core import __main__ as doctor
from simple_module_core.diagnostics import Diagnostic, DiagnosticLevel
from simple_module_core.settings.settings_hydrate import env_supplied_fields
from simple_module_db.engine.session import init_db
from simple_module_db.queries.stored_settings import SCOPE_SYSTEM, SYSTEM_SCOPE_ID, Base, Setting
from users.core.diagnostics import account_email_diagnostics


@pytest.mark.parametrize(
    ("environment", "stored_host", "stored_users", "warns"),
    [
        ({}, {}, {}, True),
        ({"SM_PUBLIC_BASE_URL": "https://env.example"}, {}, {}, False),
        ({}, {"public_base_url": ("https://host.example", "string")}, {}, False),
        ({}, {}, {"base_url": ("https://users.example", "string")}, False),
        ({}, {"forwarded_host_allowlist": ('["*.example"]', "json")}, {}, False),
        ({}, {"forwarded_host_allowlist": ('["https://example.org"]', "json")}, {}, True),
        (
            {},
            {"forwarded_host_allowlist": ('["https://example.org", "*.example"]', "json")},
            {},
            False,
        ),
        (
            {"SM_PUBLIC_BASE_URL": ""},
            {"public_base_url": ("https://host.example", "string")},
            {},
            True,
        ),
        (
            {"sm_public_base_url": ""},
            {"public_base_url": ("https://host.example", "string")},
            {},
            True,
        ),
    ],
)
def test_account_email_origin_warning(monkeypatch, environment, stored_host, stored_users, warns):
    async def stored_origins(_database_url):
        return stored_host, stored_users

    for key in (
        "SM_PUBLIC_BASE_URL",
        "sm_public_base_url",
        "SM_FORWARDED_HOST_ALLOWLIST",
        "sm_forwarded_host_allowlist",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    env_supplied_fields.cache_clear()
    monkeypatch.setattr("users.core.diagnostics._stored_origins", stored_origins)

    findings = account_email_diagnostics("sqlite+aiosqlite:///:memory:", "Users")
    if warns:
        (finding,) = findings
        assert finding.code == "SM035"
        assert finding.level == DiagnosticLevel.WARNING
    else:
        assert not findings


@pytest.mark.parametrize(
    ("seed_rows", "warns"),
    [
        ([], True),
        ([("host.public_base_url", "https://host.example", "string")], False),
        ([("users.base_url", "https://users.example", "string")], False),
    ],
)
def test_users_doctor_hook_reads_stored_settings_from_sqlite(
    monkeypatch, tmp_path, seed_rows, warns
):
    from users.module import UsersModule

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'doctor.db'}"

    async def seed() -> None:
        db = init_db(db_url, sqlite_wal=False)
        try:
            async with db.engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with db.session_factory() as session:
                for key, value, value_type in seed_rows:
                    session.add(
                        Setting(
                            scope=SCOPE_SYSTEM,
                            scope_id=SYSTEM_SCOPE_ID,
                            key=key,
                            value=value,
                            value_type=value_type,
                        )
                    )
                await session.commit()
        finally:
            await db.engine.dispose()

    asyncio.run(seed())
    for key in (
        "SM_PUBLIC_BASE_URL",
        "sm_public_base_url",
        "SM_FORWARDED_HOST_ALLOWLIST",
        "sm_forwarded_host_allowlist",
    ):
        monkeypatch.delenv(key, raising=False)
    env_supplied_fields.cache_clear()

    findings = UsersModule().doctor_diagnostics(db_url)
    if warns:
        (finding,) = findings
        assert finding.code == "SM035"
        assert finding.level == DiagnosticLevel.WARNING
    else:
        assert not findings


@pytest.mark.parametrize("invalid_result", ["exception", "wrong_type", "invalid_code"])
def test_doctor_reports_module_hook_failure_and_continues(
    monkeypatch, capsys, tmp_path, invalid_result
):
    from users.module import UsersModule

    class BrokenModule(ModuleBase):
        meta = ModuleMeta(name="BrokenModule")

        def doctor_diagnostics(self, database_url):
            if invalid_result == "wrong_type":
                return ["sensitive database connection details"]
            if invalid_result == "invalid_code":
                return [Diagnostic(DiagnosticLevel.WARNING, [], "Invalid code", self.meta.name)]
            raise ValueError("sensitive database connection details")

    monkeypatch.setenv("SM_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'absent.db'}")
    monkeypatch.setenv("SM_PUBLIC_BASE_URL", "")
    monkeypatch.setenv("SM_FORWARDED_HOST_ALLOWLIST", "[]")
    monkeypatch.setattr(doctor, "parse_dotenv", dict)
    monkeypatch.setattr(doctor, "discover_modules", lambda strict: [BrokenModule(), UsersModule()])
    monkeypatch.setattr(doctor, "run_diagnostics", lambda *args, **kwargs: [])

    assert doctor.main() == 1
    output = capsys.readouterr().err
    assert "SM036 [ERROR] BrokenModule" in output
    assert "SM035 [WARNING] Users" in output
    assert "sensitive database connection details" not in output
    assert not (tmp_path / "absent.db").exists()
