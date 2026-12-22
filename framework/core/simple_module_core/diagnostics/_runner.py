"""Entry points that assemble and print diagnostic output."""

from __future__ import annotations

import codecs
import io
import logging
import os
import select
import stat
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from simple_module_core.diagnostics._db_extensions import check_db_extensions_need_postgres
from simple_module_core.diagnostics._expression_index import (
    check_expression_indexes_unverifiable,
    module_all_tables,
)
from simple_module_core.diagnostics._migration import MigrationDiagnostics
from simple_module_core.diagnostics._module import ModuleDiagnostics
from simple_module_core.diagnostics._tenant_scope import check_unscoped_tables
from simple_module_core.diagnostics._types import Diagnostic, DiagnosticLevel

if TYPE_CHECKING:
    from simple_module_core.modules.module import ModuleBase

logger = logging.getLogger(__name__)
_printed_diagnostics: set[tuple[int, str, str, str, str | None]] = set()


def run_diagnostics(
    modules: list[ModuleBase],
    *,
    migration_state: dict | None = None,
    module_tables: set[str] | None = None,
    migrated_tables: set[str] | None = None,
    i18n_supported_locales: list[str] | None = None,
    i18n_default_locale: str | None = None,
    i18n_extra_sources: list[tuple[str, str, Path]] | None = None,
    database_dialect: str | None = None,
    i18n_unknown_overrides: dict[str, list[str]] | None = None,
    existing_index_names: frozenset[str] | None = None,
    multi_tenant: bool = False,
) -> list[Diagnostic]:
    """Convenience function to run all diagnostics.

    When ``migration_state`` is provided, also runs migration diagnostics.
    ``i18n_default_locale`` turns on the locale checks; ``i18n_supported_locales``
    is the declared locale set, and leaving it empty runs those checks against
    whatever locale files are on disk instead of skipping them entirely (see
    :class:`I18nDiagnostics`). ``i18n_extra_sources`` lets callers include
    host/ui locale dirs that aren't owned by a ``ModuleBase``.
    ``database_dialect`` (``"sqlite"``, ``"postgresql"``...) enables SM026, which
    flags expression indexes a SQLite database cannot verify, and SM029, which flags
    modules declaring ``db_extensions`` on SQLite. ``existing_index_names``
    (``sqlite_file_index_names``) limits SM026 to indexes the database lacks.
    ``i18n_unknown_overrides`` (``I18nRegistry.unknown_override_keys``) enables SM027.
    ``multi_tenant`` (the host's setting) enables SM038, which flags tables
    that are not tenant-scoped (bundled plugins excepted).
    """
    diagnostics = ModuleDiagnostics().run(modules)
    diagnostics.extend(check_unscoped_tables(modules, multi_tenant=multi_tenant))

    if database_dialect is not None:
        for mod in modules:
            diagnostics.extend(
                check_expression_indexes_unverifiable(
                    module_all_tables(mod),
                    database_dialect,
                    mod.meta.name,
                    existing_index_names=existing_index_names,
                )
            )
            diagnostics.extend(check_db_extensions_need_postgres(mod, database_dialect))

    if i18n_default_locale:
        from simple_module_core.diagnostics._i18n import I18nDiagnostics

        diagnostics.extend(
            I18nDiagnostics(
                supported_locales=i18n_supported_locales or None,
                default_locale=i18n_default_locale,
                extra_sources=i18n_extra_sources,
            ).run(modules)
        )

    if i18n_unknown_overrides:
        from simple_module_core.diagnostics._i18n import check_unknown_overrides

        diagnostics.extend(check_unknown_overrides(i18n_unknown_overrides))

    if migration_state is not None:
        migration_diag = MigrationDiagnostics()
        diagnostics.extend(
            migration_diag.check_revision_mismatch(
                current_revision=migration_state.get("current_revision"),
                head_revision=migration_state.get("head_revision"),
            )
        )
        if module_tables is not None and migrated_tables is not None:
            diagnostics.extend(migration_diag.check_table_coverage(module_tables, migrated_tables))

    return diagnostics


def print_diagnostics(diagnostics: list[Diagnostic], *, once: bool = False) -> None:
    """Print diagnostics to the current stderr, optionally once per process at boot.

    Output is best-effort: backpressure or a closed stderr truncates the report.
    The PID in the key keeps forked serving processes independent of parents.
    Boot output uses a separate raw descriptor when possible so a blocked daemon
    writer cannot hold stderr's lock during interpreter shutdown. Doctor calls
    leave ``once`` disabled so every invocation prints to the current stderr.
    """
    if not diagnostics:
        with suppress(OSError, ValueError):
            logger.info("\u2713 No module diagnostics issues found")
        return

    unique = []
    for d in diagnostics:
        if once:
            key = (os.getpid(), d.code, d.message, d.module_name, d.file)
            if key in _printed_diagnostics:
                continue
            _printed_diagnostics.add(key)
        unique.append(d)
    if not unique:
        return

    levels = Counter(d.level for d in unique)
    codes = Counter(d.code for d in unique)
    summary = (
        f"Results: {levels[DiagnosticLevel.ERROR]} error(s), "
        f"{levels[DiagnosticLevel.WARNING]} warning(s), {levels[DiagnosticLevel.INFO]} info; "
        + ", ".join(f"{code}={count}" for code, count in sorted(codes.items()))
    )
    report = "".join(f"{d}\n\n" for d in unique) + summary + "\n"
    _write_report(report, isolate=once)


def _write_report(report: str, *, isolate: bool = False) -> None:
    """Isolate boot writes from stderr's lock; abandon output on backpressure."""
    # CliRunner and pytest replace stderr after this module is imported.
    stream = sys.stderr
    if isolate and isinstance(stream, io.TextIOWrapper):
        try:
            fd = stream.fileno()
        except (OSError, ValueError):
            pass  # In-memory capture wrappers have no descriptor.
        else:
            # dup shares O_NONBLOCK; raw writes never acquire stderr's buffer lock.
            with suppress(OSError, ValueError):
                owned_fd = os.dup(fd)
                try:
                    encoding = stream.encoding or "utf-8"
                    encoder = codecs.getincrementalencoder(encoding)(errors="backslashreplace")
                    data = encoder.encode(report, final=True)
                    if stat.S_ISFIFO(os.fstat(owned_fd).st_mode):
                        for record in _pipe_records(
                            data, encoding, getattr(select, "PIPE_BUF", 512)
                        ):
                            if os.write(owned_fd, record) != len(record):
                                break
                    else:
                        remaining = memoryview(data)
                        while remaining:
                            written = os.write(owned_fd, remaining)
                            if written <= 0:
                                break
                            remaining = remaining[written:]
                finally:
                    os.close(owned_fd)
            # Do not fall back to a logger that could acquire stderr's lock.
            return
    try:
        stream.write(report)
        stream.flush()
    except (OSError, ValueError):
        with suppress(OSError, ValueError):
            logger.warning("diagnostics output truncated: stderr not writable")


def _pipe_records(data: bytes, encoding: str, limit: int) -> Iterator[bytes]:
    """Keep encoded newlines and character boundaries, including a single BOM."""
    decoder = codecs.getincrementaldecoder(encoding)()
    start = previous = 0
    boundaries = [0]
    # Newline bytes can also occur unaligned inside multibyte characters.
    for end in range(1, len(data) + 1):
        character = decoder.decode(data[end - 1 : end])
        if not character:
            continue
        if character == "\n":
            if end - start <= limit:
                yield data[start:end]
            else:
                newline = data[previous:end]
                stop = max(
                    boundary for boundary in boundaries if boundary - start <= limit - len(newline)
                )
                yield data[start:stop] + newline
            start = end
            boundaries = [end]
        elif end - start <= limit:
            boundaries.append(end)
        previous = end
    if start < len(data):
        yield data[start : boundaries[-1]]
