"""A stand-in host for the tests of a module that lives in its own repo.

``app`` and the HTTP clients boot a whole application, which needs a host's root
template and Alembic config. An app has them; a standalone module does not, so
its scaffolded API tests failed until someone built a host by hand.
"""

from __future__ import annotations

import os
from pathlib import Path

from simple_module_core.migrations.support import resolve_alembic_ini, resolve_project_root

STUB_HOST = Path(__file__).resolve().parent.parent / "stub_host"


def use_stub_host_without_a_host() -> None:
    """Point ``SM_PROJECT_ROOT`` at the stub when the tests run outside any host.

    An explicit ``SM_PROJECT_ROOT`` wins, and so does a real host at or above the
    working directory.
    """
    if os.environ.get("SM_PROJECT_ROOT"):
        return
    root = resolve_project_root()
    if resolve_alembic_ini(root) is not None:
        return
    if any((root / d).is_dir() for d in ("templates", "host/templates")):
        return
    os.environ["SM_PROJECT_ROOT"] = str(STUB_HOST)
