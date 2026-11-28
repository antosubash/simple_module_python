"""``{{CLI_NAME}}``: command line for {{HOST_NAME}}'s REST API."""

from __future__ import annotations

import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from simple_module_remote import build_cli
from simple_module_remote.generate.tree import TreeError

try:
    __version__ = version("{{CLI_DIST_NAME}}")
except PackageNotFoundError:  # pragma: no cover - source checkout without install
    __version__ = "0.0.0"

PACKAGE_DIR = Path(__file__).parent
SCHEMA_PATH = PACKAGE_DIR / "openapi.json"
DEFAULTS_PATH = PACKAGE_DIR / "defaults.toml"
CLI_NAME = "{{CLI_NAME}}"


def make_cli(**kwargs: Any) -> Any:
    """Build the click group (tests pass ``transport=`` and ``keyring_backend=``)."""
    return build_cli(CLI_NAME, SCHEMA_PATH, DEFAULTS_PATH, version=__version__, **kwargs)


def main() -> None:
    try:
        cli = make_cli()
    except (TreeError, OSError, ValueError) as exc:
        sys.stderr.write(f"{CLI_NAME}: cannot load the bundled command schema: {exc}\n")
        sys.exit(1)
    cli()
