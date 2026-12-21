"""Which module registered each permission key (feeds diagnostic SM041)."""

from __future__ import annotations

from collections.abc import Collection


class PermissionKeyOwners:
    """Mixin for ``PermissionRegistry``: attribute registered keys to the module in turn."""

    _owner = ""

    def set_owner(self, name: str) -> None:
        """Attribute the keys registered from now on to module *name* (``""`` clears it)."""
        self._owner = name

    def _own(self, keys: Collection[str]) -> None:
        if not self._owner:
            return
        owners = self.__dict__.setdefault("_key_owners", {})
        for key in keys:
            key = getattr(key, "value", key)  # an enum member keys like its string
            if self._owner not in owners.setdefault(key, []):
                owners[key].append(self._owner)

    @property
    def key_owners(self) -> dict[str, list[str]]:
        """Static keys by the modules that registered them (set with :meth:`set_owner`)."""
        return {key: list(owners) for key, owners in self.__dict__.get("_key_owners", {}).items()}
