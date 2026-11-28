"""Client-only engine for a per-project CLI over a simple_module app's REST API."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("simple_module_remote")
except PackageNotFoundError:  # pragma: no cover - source checkout without install
    __version__ = "0.0.0"

from simple_module_remote.commands.root import build_cli
from simple_module_remote.curated.provider import CuratedContext, CuratedError, CuratedProvider

__all__ = ["CuratedContext", "CuratedError", "CuratedProvider", "__version__", "build_cli"]
