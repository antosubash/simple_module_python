# Resource-scoped access

Permissions are global `<module>.<verb>` strings: they say a principal may edit
*notes*, not *this* note. Resource-scoped access answers the object-level
question ("this user may see this note because they own it, it was shared with
them, or it is public") once per resource type, so detail and list endpoints
enforce the same rule and give the same 404/403 answers (GH #526).

## The pieces

| Piece | Package | Role |
|---|---|---|
| `ResourcePolicy` | `simple_module_core.access.resources` | Protocol: `filter(principal, action, stmt)` and `can(principal, action, obj)` |
| `ResourcePrincipal` | `simple_module_core.access.resources` | `user_id`, resolved permissions, live roles/tenant and trusted module context |
| `ResourceType`, `ResourceTypeRegistry` | `simple_module_core.access.resources` | What `register_resource_types` declares; read at `app.state.sm.resource_types` |
| `OwnedResourcePolicy`, `select_by_id`, `load_authorized`, `resolve_can_map`, `resolve_can` | `simple_module_db.queries.resource_policy` | The stock owner / public / shared policy and batched UI ability helpers |
| `RequiresResource`, `resource_principal` | `simple_module_hosting.auth.resource_deps` | FastAPI dependencies |
| `sharing` module (optional) | `modules/sharing` | A generic `sharing_resource_share` table, grant/revoke API, admin page |

Actions are plain strings; `ACTION_VIEW`, `ACTION_EDIT`, `ACTION_DELETE` and
`ACTION_SHARE` are provided. `view` is special: it decides 404 versus 403.

## Replacing a resource type

Use `app.state.sm.resource_types.replace(ResourceType(...))` in the host's
[customize callback](lifecycle.md#host-overrides). The new type's name selects
the existing entry. Policy, ID selector and share-role declarations are replaced
together after the same validation as `register`; invalid input leaves the old
type intact. A missing name raises `KeyError`. Plain `register` continues to
reject duplicate names with `ResourceTypeError`. Previously retained type
objects are not mutated; consumers should look up the registry entry.

## `filter` is the authority, `can` is a fast path

`filter` narrows a `SELECT` to the rows the principal may act on. It is a
`WHERE` on your own statement, so `paginate()` counts exactly the rows it lists
and tenant / soft-delete filters still apply. `can` decides for one loaded row
from the facts the row carries (owner, visibility, bypass permission). It may
answer `False` where `filter` would admit the row, because a share lives in
another table. Callers that get `False` from `can` fall back to `filter`, never
the other way round.

## Declaring a policy

```python
from simple_module_core.access.resources import ResourceType
from simple_module_db.queries.resource_policy import OwnedResourcePolicy, select_by_id

NOTE_POLICY = OwnedResourcePolicy(
    Note.owner_id,
    bypass_perm=PERM_NOTES_MANAGE,  # required: None means nobody bypasses
    visibility_col=Note.visibility,  # 'public' rows are viewable by anyone
    share_exists=share_exists_for(NOTE_TYPE, Note.id),  # optional, from `sharing`
)


class NotesModule(ModuleBase):
    def register_resource_types(self, registry):
        registry.register(
            ResourceType(name=NOTE_TYPE, policy=NOTE_POLICY, select_by_id=select_by_id(Note))
        )
```

The predicate is `owner_col == user_id OR visibility_col == 'public' (view only)
OR EXISTS(share granting the action)`. A principal holding `bypass_perm`, or the
admin wildcard when a bypass permission is set, sees every row. `bypass_perm` is
keyword-required so the escape hatch is always written down; pass `None` to say
nobody bypasses ownership, not even an admin.

`share_exists` is injected as a `(principal, action) -> EXISTS(...) | None`
factory. The framework never imports the `sharing` module (SM009). A module can
supply its own bespoke share table the same way. Custom share roles (for
example a `manager` role that may reshare) are declared per type with
`ResourceType.share_roles`; see [sharing](../modules/sharing.md).

If the type can be shared, also call `forget_resource(db, NOTE_TYPE, note.id.hex)`
from `sharing.contracts` whenever you delete a row of it, in the same transaction;
otherwise its share rows stay behind. See
[sharing: Cleanup](../modules/sharing.md#cleanup).

## Detail endpoints: `RequiresResource`

```python
def note_stmt(note_id: uuid.UUID):
    return select(Note).where(Note.id == note_id)


@router.patch("/{note_id}")
async def edit(note: Note = Depends(RequiresResource(NOTE_POLICY, ACTION_EDIT, note_stmt))): ...
```

`loader` is an ordinary FastAPI dependency (it may take path and query
parameters) that returns the unfiltered `SELECT`. The row is loaded only through
`policy.filter`, never `session.get` on a raw id:

- not visible (`view`) → **404**, the same answer as a missing row, so ids
  cannot be probed;
- visible but the action is not allowed → **403** `PermissionDenied` with
  `permission == "resource:<action>"`.

**API tokens.** `RequiresResource` counts as a permission gate for the
[token guard](./permissions.md) only when you pass `permission=`. It then also
enforces that permission, capped at the token's scopes, before loading. Without
`permission=`, an API token is refused on the route like on any route that
names no permission. The policy still applies to tokens on top of the
permission.

## List endpoints

```python
@router.get("/")
async def list_notes(
    who: ResourcePrincipal = Depends(resource_principal),
    db=Depends(get_db),
    params: PageParams = Depends(page_params),
):
    stmt = NOTE_POLICY.filter(who, ACTION_VIEW, select(Note).order_by(Note.created_at))
    return await paginate(db, stmt, params)
```

A row the principal may not see never leaves the database, and the count
matches the list.

## Passing abilities to Inertia (`resolve_can_map` and `resolve_can`)

When an Inertia page needs per-row flags to show or hide Edit, Delete, or Share
controls, resolve them in a batch with `resolve_can_map` (or `resolve_can` for a
single row). Both helpers require a single-column primary key (`ValueError`
otherwise, even when `rows` is empty):

```python
from simple_module_db.queries.resource_policy import resolve_can, resolve_can_map


@router.get("/notes")
async def notes_index(
    who: ResourcePrincipal = Depends(resource_principal),
    db=Depends(get_db),
    params: PageParams = Depends(page_params()),
    inertia=Depends(get_inertia),
):
    stmt = NOTE_POLICY.filter(who, ACTION_VIEW, select(Note).order_by(Note.created_at))
    page = await paginate(db, stmt, params)
    can_map = await resolve_can_map(db, NOTE_POLICY, who, Note, page.items)
    return await inertia.render(
        "Notes/Index",
        {
            "items": [
                {**NoteOut.model_validate(note).model_dump(mode="json"), "can": can_map[note.id]}
                for note in page.items
                if note.id in can_map
            ],
        },
    )


@router.get("/notes/{note_id}")
async def notes_show(
    note: Note = Depends(RequiresResource(NOTE_POLICY, ACTION_VIEW, note_stmt)),
    who: ResourcePrincipal = Depends(resource_principal),
    db=Depends(get_db),
    inertia=Depends(get_inertia),
):
    can = await resolve_can(db, NOTE_POLICY, who, Note, note)
    if can is None:
        raise HTTPException(status_code=404)
    return await inertia.render(
        "Notes/Show",
        {
            "note": NoteOut.model_validate(note).model_dump(mode="json"),
            "can": can,
        },
    )
```

- **No existence oracle (404 vs 403) and active-scope safety.** Pass rows loaded
  under the active tenant and soft-delete scope. Built-in `SoftDeleteMixin` and
  `MultiTenantMixin` scopes are enforced before the `policy.can()` fast path,
  and `ACTION_VIEW` is always checked first; any row the principal may not view
  is omitted from `resolve_can_map` and returns `None` from `resolve_can`, even
  when `ACTION_VIEW` is omitted from `actions`.
- **No N+1 and truthful with `sharing`.** `ACTION_VIEW` checks the in-memory
  `policy.can()` fast path first and runs at most one batched `policy.filter()`
  query per chunk for in-scope rows not resolved in memory (such as shared rows,
  custom-scoped models, or rows with unloaded columns). Each remaining action
  then checks `policy.can()` on the confirmed visible rows and runs at most one
  batched `policy.filter()` query per chunk where `can()` answered `False` or
  was skipped for unloaded columns. Empty `rows` or loaded rows fully resolved
  by `can()` (such as an owner's own rows or a bypass admin) run zero queries.
  In `notes_show` above, a share-only viewer incurs one extra `ACTION_VIEW`
  recheck in `resolve_can` (which also catches a share revoked or expired after
  `RequiresResource` ran).
- **Caller-controlled action keys.** Output is strictly `dict[str, bool]` over
  the caller-supplied `actions` sequence (defaulting to `view`, `edit`,
  `delete`, `share`); the resolver never derives keys from `bypass_perm`,
  principal permissions, role names, or `ResourcePrincipal.context`.
- **UI hints only.** Serialized `can` flags only control what the client
  renders. Server-side `RequiresResource` remains mandatory on every mutating
  route.

## The optional `sharing` module

Install `simple_module_sharing` for a generic share table instead of a bespoke
one. Shares are tenant-scoped, hard-deleted on revoke, and an expired share is
ignored in SQL. Granting checks that the resource type is registered, that the
granter passes the owning policy's `share` action, and that the grantee exists
in the [user directory](./user-directory.md). See
[the module page](../modules/sharing.md).
