"""Doctor's run of each module's ``doctor_diagnostics`` hook, and SM036 when one fails."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

HOOK_FAILED_CODE = "SM036"
_UNREADABLE_STATE = "Could not read the migration state"
_UNREACHABLE = "Could not reach the database"


def database_unreachable(findings: Iterable[Diagnostic]) -> bool:
    """Whether SM010 or SM033 already said the database could not be opened."""
    return any(
        (f.code == "SM033" and _UNREACHABLE in f.message)
        or (f.code == "SM010" and f.message.startswith(_UNREADABLE_STATE))
        for f in findings
    )


def _is_code_bug(exc: Exception) -> bool:
    """A plain Python error (``KeyError``, ``FileNotFoundError``), not a failed connection.

    Drivers raise their own classes. asyncio raises a bare ``OSError`` when every
    address of a host refuses.
    """
    if type(exc) is OSError or isinstance(exc, (ConnectionError, TimeoutError)):
        return False
    return type(exc).__module__ == "builtins"


def _hook_failed(module_name: str, exc: Exception, *, db_down: bool) -> Diagnostic:
    # Hooks may touch credentials: the class name is shown, never the text.
    kind = type(exc).__name__
    if db_down and not _is_code_bug(exc):
        # SM010/SM033 already name the database; this module is not at fault.
        return Diagnostic(
            level=DiagnosticLevel.WARNING,
            code=HOOK_FAILED_CODE,
            module_name=module_name,
            message=(
                f"The doctor_diagnostics hook could not run ({kind}), most likely because "
                "the database is unreachable (see SM033/SM010 above)"
            ),
            suggestion="Fix SM_DATABASE_URL or start the database, then re-run `make doctor`.",
        )
    return Diagnostic(
        level=DiagnosticLevel.ERROR,
        code=HOOK_FAILED_CODE,
        module_name=module_name,
        message=f"The module's doctor_diagnostics hook failed ({kind}).",
        suggestion=(
            "Check the module's diagnostic hook and deployment configuration; call it "
            "directly in a Python shell to see the error."
        ),
    )


def run_doctor_hooks(
    modules: Sequence[ModuleBase], database_url: str, earlier: Sequence[Diagnostic]
) -> list[Diagnostic]:
    """Each module's ``doctor_diagnostics(database_url)``; *earlier* are the findings so far."""
    db_down = database_unreachable(earlier)
    found: list[Diagnostic] = []
    for module in modules:
        try:
            findings = tuple(module.doctor_diagnostics(database_url))
            if any(
                not isinstance(finding, Diagnostic)
                or not isinstance(finding.level, DiagnosticLevel)
                or not isinstance(finding.code, str)
                for finding in findings
            ):
                raise TypeError("Invalid module doctor diagnostic")
            found.extend(findings)
        except Exception as exc:
            found.append(_hook_failed(module.meta.name, exc, db_down=db_down))
    return found
