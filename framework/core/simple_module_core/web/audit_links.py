"""Audit-link registry — modules teach the audit log how to reach their records.

An audit entry stores the *model class name* and primary key of the row that
changed (``StoredFile``, ``a91f3c2b…`` — ``snapshot_changes`` records
``type(obj).__name__``, never ``__tablename__``). That is enough to prove what
happened and useless for doing anything about it: the reader has an id and no
way to open the record it names.

A module declares where its rows live via
:meth:`~simple_module_core.modules.module.ModuleBase.register_audit_links`; the host
collects them into one registry at boot and stores it on
``app.state.sm.audit_links``.

**A link is a route, not an authorisation.** The registry does not verify the
row exists or that the reader may open it — following a link to a deleted
record lands on that screen's own 404, and permissions are enforced by the
target route as usual.

The one exception is ``label_permission``: the *name* of a row travels in the
audit payload itself, so no downstream route ever gets the chance to refuse it.
A module whose row names disclose something it gates elsewhere says so there,
and readers without that permission see the id instead.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

LabelResolver = Callable[[Any, list[str]], Awaitable[dict[str, str]]]
"""Batch "what is this row called" for one entity type.

Called with the request's database session and every entity id of that type on
the page, and returns ``{entity_id: display name}``. Ids it cannot name are
simply absent — the caller falls back to the id, which is what the audit row
actually stored.

The session is typed ``Any`` because ``simple_module_core`` must not depend on
SQLAlchemy; in practice it is the ``AsyncSession`` the request is already
using, so a resolver adds one query per entity type per page and no session
management of its own.
"""

_ID_PLACEHOLDER = "{id}"


@dataclass(frozen=True)
class AuditLink:
    """Where the records of one audited model can be viewed.

    Args:
        entity_type: The **model class name**, matching
            ``AuditEntry.entity_type`` (e.g. ``"User"``, not ``"users_user"``).
            ``snapshot_changes`` records ``type(obj).__name__``, so keying this
            off ``__tablename__`` silently never matches — and because an
            unmatched lookup falls back to showing ``entity_type`` as the
            label, a table-name key looks like it worked.
        url_template: Path containing ``{id}``, substituted with the entity id
            (e.g. ``"/admin/users/{id}/edit"``). Empty means *these rows have
            no screen* — join tables and stored files are audited but have
            nowhere to open — and the cell renders the name unlinked. A module
            still registers those, because it is the only thing that knows what
            the table is called and what its rows are named.
        label: Human-readable name for the entity kind, shown instead of the
            raw class name (e.g. ``"User account"``).
        label_key: Catalog key for ``label``. Empty, or unresolved, falls back
            to ``label`` — a missing translation shows English rather than a
            raw dotted key. Rows are rendered server-side, so the audit view
            translates these before they reach the page.
        table_name: ``__tablename__`` of the table these rows live in
            (``"users_user"``), shown as the type tag beside the row's name.
            Not derivable from ``entity_type`` in either direction, so the
            module that owns the table states both. ``None`` falls back to the
            class name.
        label_resolver: Optional :data:`LabelResolver` naming individual rows.
            Without it a reader gets a primary key and has to paste it into
            another screen to learn which record changed; only the owning
            module knows that a ``Setting`` is named by its key and a ``User``
            by ``full_name or email``. Excluded from equality: it is typically
            a closure, and two boots would build two unequal objects out of one
            module — a registry conflict is about two modules claiming one
            entity type, which the identity fields already express.
        label_permission: Permission a reader must hold before
            ``label_resolver`` is *run* for them. Empty — the default — means
            the name is safe for anyone allowed to read the audit trail at all.
            Set it when naming the row discloses something the module gates
            elsewhere: ``users`` names an account by ``full_name or email``, so
            without this an ``audit_log.view`` grant is a back door onto the
            user directory that ``users.manage`` guards at the front. Denied
            readers still see the row, the action and the id — the audit trail
            stays complete, it just stops volunteering the name.
        user_id_field: Model field identifying the user these rows belong to.
            Used by the target-user filter, independently of the audit actor.
            Set through ``for_model`` so the model is available for live lookups.
        model: Table model retained by ``for_model`` for live ownership lookups.
            Excluded from repr and equality.
    """

    entity_type: str
    url_template: str
    label: str = ""
    label_key: str = ""
    table_name: str | None = None
    label_resolver: LabelResolver | None = field(default=None, compare=False)
    label_permission: str = ""
    user_id_field: str | None = None
    model: type | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.url_template and _ID_PLACEHOLDER not in self.url_template:
            raise ValueError(
                f"AuditLink for {self.entity_type!r} has url_template "
                f"{self.url_template!r}, which contains no {_ID_PLACEHOLDER} — "
                f"every row would link to the same page"
            )

    @classmethod
    def for_model(
        cls,
        model: type,
        *,
        url_template: str,
        label: str = "",
        label_key: str = "",
        label_resolver: LabelResolver | None = None,
        label_permission: str = "",
        user_id_field: str | None = None,
    ) -> AuditLink:
        """Build the link for a SQLModel table class.

        Fills ``entity_type`` from ``model.__name__`` (the class name, never the
        table name) and ``table_name`` from ``model.__tablename__``, so a caller
        cannot key it off the wrong one. ``model`` must be a table model.

        ``user_id_field`` optionally names the mapped field holding the owning
        user's id. It enables target-user filtering even with an empty
        ``url_template`` for linked rows that have no individual screen.
        """
        return cls(
            entity_type=model.__name__,
            url_template=url_template,
            label=label,
            label_key=label_key,
            table_name=model.__tablename__,
            label_resolver=label_resolver,
            label_permission=label_permission,
            user_id_field=user_id_field,
            model=model,
        )

    def url_for(self, entity_id: str) -> str | None:
        """The row's page, or ``None`` for unlinked types or bulk ``"*"`` summaries."""
        if not self.url_template or entity_id == "*":
            return None
        return self.url_template.replace(_ID_PLACEHOLDER, entity_id)


class AuditLinkRegistry:
    """Aggregates every module's :class:`AuditLink` declarations.

    Populated once during boot (``register_audit_links`` hook) and read
    thereafter by the audit log view when it renders each row.
    """

    def __init__(self) -> None:
        self._links: dict[str, AuditLink] = {}

    def register(self, link: AuditLink) -> None:
        existing = self._links.get(link.entity_type)
        if existing is not None and existing != link:
            raise ValueError(
                f"Two modules claim audit links for {link.entity_type!r}: "
                f"{existing.url_template!r} and {link.url_template!r}"
            )
        self._links[link.entity_type] = link

    def attach_url_template(self, entity_type: str, url_template: str) -> None:
        """Attach a screen URL to an already-registered unlinked entity type.

        Lets a module that owns the UI screen (e.g. ``permissions`` editing a
        ``Role`` owned by ``users``) supply the route without importing the
        owner's model or creating a phantom link when that owner is absent.
        """
        existing = self._links.get(entity_type)
        if existing is None:
            return
        if existing.url_template and existing.url_template != url_template:
            raise ValueError(
                f"Two modules claim audit links for {entity_type!r}: "
                f"{existing.url_template!r} and {url_template!r}"
            )
        self._links[entity_type] = replace(existing, url_template=url_template)

    def get(self, entity_type: str) -> AuditLink | None:
        return self._links.get(entity_type)

    @property
    def all_links(self) -> dict[str, AuditLink]:
        return dict(self._links)
