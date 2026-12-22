# background_tasks

Celery + Redis task queue with persistent history, an admin UI for monitoring + retrying tasks, and a live worker dashboard. Other modules drop `@celery.task`-decorated functions into their `tasks.py` and they're auto-discovered at boot.

## ModuleMeta

| Field | Value |
|---|---|
| `name` | `BackgroundTasks` |
| `route_prefix` | `/api/background_tasks` |
| `view_prefix` | `/admin/background-tasks` |
| `depends_on` | `[]` (optional: `["Settings"]`) |

## Redis connection

Set `SM_REDIS_URL` on the web, worker and beat processes. One URL seeds the
Celery broker and result backend, Redis leases and shared rate limiting.
Generated Compose files use `SM_REDIS_URL=redis://redis:6379/0` for all three;
`smpy docker add-worker` copies it from the existing worker. Celery's result
keys are namespaced, so the broker and backend can share a Redis database.
Production rejects localhost URLs even when supplied only through `SM_REDIS_URL`.

`SM_BG_TASKS_BROKER_URL` and `SM_BG_TASKS_RESULT_BACKEND` are supported,
non-deprecated per-field overrides for separate Redis databases or connections,
and for non-Redis transports (for example AMQP and a SQL result backend). They
take precedence over `SM_REDIS_URL` and stored settings. To split the broker and
results across Redis databases, set these on the web, worker and beat processes:

```dotenv
SM_BG_TASKS_BROKER_URL=redis://host:6379/4
SM_BG_TASKS_RESULT_BACKEND=redis://host:6379/5
```

`SM_REDIS_URL` can remain set for shared Redis services. Only an override that
exactly equals the configured `SM_REDIS_URL` logs an INFO hint that it is
redundant and can be removed. Different values, or overrides used without
`SM_REDIS_URL`, log no hint.

## Writing a task

```python
# modules/orders/orders/tasks.py
from celery import shared_task


@shared_task(name="orders.send_receipt")
def send_receipt(order_id: int) -> None: ...
```

That's it. Celery's `autodiscover_tasks(packages, related_name="tasks")` finds it at worker startup — no extra registration. From request code:

```python
from orders.tasks import send_receipt

send_receipt.delay(order_id=42)
```

Every dispatch / start / completion / failure / retry / revoke is recorded in the `background_tasks_task_execution` table by Celery signal handlers, so you can see history even after the Celery result backend has expired the result.

Task arguments and keyword arguments are stored using Kombu's JSON representation, retaining type envelopes for supported values such as datetime, UUID and Decimal. Administrative retries decode these envelopes before publishing, so task bodies receive the original types (#754).

Tenant validation runs before publication on the configured Celery app's `send_task` path, shared by `apply_async`, `delay` and signatures; the app's task class validates `apply_async` itself too, so eager runs (`task_always_eager`) are checked and stamped with the caller's tenant and owner. An explicit `sm_tenant_id` that differs from the bound tenant raises `TenantIsolationError` and sends no message (#752).

Custom bases passed to `@app.task(base=...)` or `@shared_task(base=...)` keep the same validation, including eager runs. The tenant wrapper runs before the custom base's `apply_async` override and delegates to it through `super()`, preserving default-header merging. Bases that cannot be composed with the wrapper raise a `TypeError` when the task is registered (#765).

Worker tenant, owner and log bindings are local to each execution and restore in nesting order, including eager child tasks and overlapping executions of the same task UUID. A worker task without tenant/owner headers never inherits an earlier execution's binding: it runs with no owner and with the install's `default_tenant` (or no tenant). An in-process run (`apply()`, eager mode) is its caller's own context and keeps the caller's tenant and owner (#751).

Results use Kombu's JSON representation, including type envelopes for values such as datetimes. Non-dict results are wrapped in `{"value": ...}`; `None` stays null. Results unsupported by that encoder, or holding NaN/Infinity (which a PostgreSQL JSON column refuses), fall back to `{"value": repr(result)}` so serialization does not undo success tracking.

## Enqueueing from inside a transaction

`send_receipt.delay(...)` publishes *now*. If the request that called it is still writing the row the task will read, two things go wrong: a fast worker (or eager mode, which runs the task inside the publish) starts before the row is visible, and if the commit then fails the task is queued against a row that never existed. Publish after commit instead:

```python
from background_tasks import enqueue_after_commit


async def place(self, data: OrderCreate) -> OrderOut:
    order = Order(**data.model_dump())
    self.db.add(order)
    await self.db.flush()
    enqueue_after_commit(self.db, send_receipt, order.id)
    return OrderOut.model_validate(order)
```

`enqueue_after_commit(db, task, *args, **kwargs)` sends `task` once `db`'s transaction commits and drops it if the transaction rolls back or the commit fails. It returns the Celery task id the message will carry, reserved up front, so you can store it on your own row in the same transaction.

- `task` is a task (`send_receipt`), a signature for routing options (`send_receipt.s().set(queue="mail", countdown=30)`), or a registered task name (`"orders.send_receipt"`, sent through `celery.current_app`).
- In a request (`get_db`), the publish runs from the session's `on_commit` hook — after the commit, before the response leaves.
- Any other session — a task body's sync session, a CLI script's own `async with session.begin()` — hangs it off SQLAlchemy's `after_commit` event instead, and drops it when the outermost transaction ends without committing. Publishing then blocks the committing thread for the length of one kombu publish.
- The task runs as the tenant bound when you called `enqueue_after_commit` and belongs to the user bound then, not whatever is bound at commit time.
- Releasing a savepoint never publishes early. Rolling back a savepoint discards its queued publishes, including those from released child savepoints; other publishes still wait for the root commit.

**Delivery is at-most-once.** The publish intent lives only in memory. A broker
failure after commit is logged as `background_tasks.after_commit.publish_failed`
without retry; a process exit between commit and publish also loses the job.
For must-run work, use the event bus's `publish_durable(event, db)` with a durable
handler (see durable events below), which persists outbox intent in the same
transaction. This helper itself provides no execution or redelivery guarantee.

File storage recovers missing checksum jobs with the hourly
`file_storage.reconcile_checksums` beat task: it re-enqueues up to 500 completed,
non-deleted files whose checksum is null and whose creation was more than 30
minutes ago, across tenants. Failed publishes remain eligible on subsequent
runs. Run beat and a worker for this recovery; duplicate checksum jobs are safe.

- A publish that fails after the commit is logged, not raised: the transaction is already durable.

The admin retry buttons follow the same rule — the new `pending` row commits first, then the task is sent (GH #452). If the send itself then fails, the new row is flipped to `failed` so the retry buttons can pick it up again; a task with no row is neither.

## Long-running tasks: heartbeats and stuck thresholds

The beat sweep flips a `running` row to `stuck` once its `heartbeat_at` is older than the stuck threshold (`stuck_after_seconds`, default 300), which makes it retry-eligible. The signal handlers only stamp the heartbeat when a task starts and finishes, so a task that runs longer than the threshold must say it is still alive, or it can be retried — and run twice — while the first run is still working.

Call `heartbeat()` from the task body's loop:

```python
from background_tasks import heartbeat
from celery import shared_task


@shared_task(name="reports.rebuild")
def rebuild(report_id: int) -> None:
    for chunk in chunks(report_id):
        process(chunk)
        heartbeat()
```

It refreshes `heartbeat_at` on the current execution's row (found through Celery's `current_task`), writing at most once every 30 seconds per task however often you call it, so calling it on every iteration is fine; `heartbeat(force=True)` skips the throttle. Outside a running task it does nothing and returns `False`, so shared helpers can call it unconditionally. It only touches a row that is still `running` — a heartbeat never revives a row the sweep already declared stuck.

A task whose steps are legitimately longer than the global threshold can declare its own, in seconds:

```python
@shared_task(name="exports.full_dump", stuck_after=4 * 3600)
def full_dump() -> None: ...
```

Celery copies extra decorator options onto the task class; the sweep reads `stuck_after` off the task registry of the worker running it (which autodiscovers every module's tasks), and falls back to `SM_BG_TASKS_STUCK_AFTER_SECONDS` / the default for tasks without one. No column or migration is involved, so the threshold always matches the deployed code. A shorter `stuck_after` works too, for tasks that should never take long. Keep any threshold well above 30 seconds, or the heartbeat throttle alone can let a live task look stale.

Not provided: an automatic heartbeat thread. A task that blocks in one long call (a single huge query, an external process) cannot heartbeat from inside it — give it a `stuck_after` that covers the call instead.

## Progress and owner-scoped status

A task can report how far along it is, and the user whose request enqueued it can poll that without any `background_tasks.*` permission:

```python
@shared_task(name="reports.rebuild")
def rebuild(report_id: int) -> None:
    chunks = list(chunks_of(report_id))
    for i, chunk in enumerate(chunks, start=1):
        process(chunk)
        heartbeat(progress=(i, len(chunks)), message=f"chunk {i}", phase="rebuild")
```

`progress=(done, total)`, `message` (255 characters) and `phase` (64) are stored on the execution row. They share the heartbeat's 30-second throttle: a throttled call keeps only the latest report and the next write carries it, and `done == total` bypasses the throttle. Eager SQLite writes on an event-loop thread are queued in call order, so progress may appear after the task returns. None of these columns is audited, so reporting progress adds no `audit_log` rows.

The enqueuing user is recorded as `owner_user_id` from the `sm_owner_id` message header (stamped from `current_user_id` next to the tenant header, at publish or when you call `enqueue_after_commit`). A task that enqueues another task passes the owner on, and a retry keeps the original owner rather than adopting the operator. Beat and other platform publishes have no owner.

`GET /api/background_tasks/tasks/{celery_task_id}/status` returns a `TaskStatusDTO`: status, the progress fields, timestamps and the exception's type name. It never returns args, kwargs, result, traceback or an error message. Holders of `background_tasks.view` may see any task. Everyone else must act in the task's active tenant when multi-tenancy is enabled, and must either own the task or have `view` access to its attached resource. Unknown tasks, unknown resource types, malformed IDs, missing/deleted resources and denied access all return the same `404`. Resource authorization is checked afresh through the registered policy's filtered loader, so revoking a share removes visibility immediately. The task detail page shows a progress bar once a report exists.

Attach a resource explicitly to a signature before enqueueing it (#709):

```python
from background_tasks import enqueue_after_commit, with_task_resource

job = with_task_resource(
    import_images.s(collection_id),
    resource_type="images.collection",
    resource_id=str(collection_id),
)
task_id = enqueue_after_commit(db, job)
```

The helper returns a cloned signature and merges validated headers. The type must be a dotted resource type name, and the ID a nonempty string of at most 255 characters without control characters. Register the type in `app.state.sm.resource_types` through the module's `register_resource_types` hook. The reference survives worker-only tracking and administrative retries; unrelated child tasks never inherit it automatically. Resource viewers receive only the status DTO, with no retry or admin authority. Progress messages are visible to these viewers: avoid secrets in them. Migration `b31a70971001` adds nullable `resource_type` / `resource_id` columns with a both-or-neither constraint; existing tasks keep their owner/operator visibility.

## Domain rows that mirror a task

A module often keeps its own status for work done by a task (`dataset.status = "validating"`). Nothing tells that row when the task dies: a `kill -9` of the whole worker fires no `on_failure`, the beat sweep only flips the **execution** row to `stuck` after the threshold, and no event is published for `stuck`. `TaskFailed` covers only ordinary failures, and only in the web process. Design the row so it never depends on being told:

1. Store the task id on the row (`dataset.task_id = enqueue_after_commit(...)`) and keep the status you set yourself coarse: `pending`, `done`, `failed`.
2. Set the final state inside the task body, in a `try`/`except` that records `failed` for errors you can catch, and make that write idempotent. A task whose whole worker was killed is redelivered (on Redis after the visibility timeout, on RabbitMQ when the connection drops) and may also be retried by an admin, so the body can run twice. A single killed pool process (for example an out-of-memory kill) is different: Celery marks that execution `failed` and, unless `task_reject_on_worker_lost` is set, does not redeliver it.
3. For everything the task body cannot report (killed worker, stuck, revoked), read the execution row instead of trusting your own. Let your page poll `GET /api/background_tasks/tasks/{celery_task_id}/status` while the row is not final, and show "failed, retry" when it answers `stuck`, `failed` or `revoked`. A beat entry of your own can do the same for rows older than your stuck threshold: select your non-final rows, read `TaskExecution.status` by `celery_task_id` and flip them. `contracts/` has no helper for this lookup, so import the model from `background_tasks.models`, only read from it, and declare `depends_on=["BackgroundTasks"]`.
4. An admin **Retry** creates a new execution with a new task id, so your stored id goes stale. Subscribe to `TaskRetried` (fields `original_id` and `new_id` are execution ids; load both rows to get their `celery_task_id`) and move your row to the new id. `TaskRetried` is published from the web process, in-process only.

## Execution tracking

The DB-backed, restart-required settings `execution_tracking` (default `full`) and `track_publish` (default `True`) control execution history (#710). They deliberately have no environment source. Web and worker processes freeze them into Celery configuration at startup; the publish signal never queries settings.

| Mode | Records |
|---|---|
| `full` | Publish, prerun, terminal transitions, retries, postrun and heartbeats (existing behavior) |
| `terminal` | Success, final failure and revocation only |
| `failures` | Final failure and revocation only; no intermediate retries |
| `off` | No execution tracking |

Resolution is per-message header → `@shared_task(sm_tracking=...)` option → configured default. Public `TrackingMode` values and `SM_TRACKING_HEADER` avoid hardcoded header names:

```python
from celery import shared_task
from background_tasks import SM_TRACKING_HEADER, TrackingMode


@shared_task(sm_tracking=TrackingMode.FAILURES)
def resize_image(image_id): ...


# Override this one message, retaining the task's usual default otherwise.
resize_image.s(image_id).set(headers={SM_TRACKING_HEADER: TrackingMode.OFF}).apply_async()
```

All reduced modes skip publish/prerun/postrun tracking and `heartbeat()` without opening a tracking session. `track_publish=False` also skips the publisher-side DB write for `full`: the worker creates the row from message metadata, retaining owner, tenant, queue, arguments and resource. Tenant/owner message stamping and worker context restoration/cleanup still run in every mode. Invalid tracking overrides fall back to `full`, so malformed metadata cannot hide a failure. The internal outbox sweep defaults to `failures` through this same policy.

Reduced modes lose live progress, stuck detection and some history/retry information. Worker-first tracking returns `404` until the worker creates a row; reduced modes may have no row until a recorded terminal event, or ever for successful failures-only/off tasks. Broker publishing itself remains synchronous. Administrative retries still reserve their own attempt rows transactionally before publishing, and are always published with `full` tracking so the reserved `pending` row can advance.


## Retained task and app logs

Opt-in: with `log_sink_enabled` on, every log line at or above `log_sink_level` (default `INFO`) from the web process and from workers is kept in `background_tasks_log_record` for `log_retention_days` (default 7). It is off by default because it writes a row per line. The three settings are in the **Logs** group; changing the first two needs a restart of the web process and the workers.

Lines are queued in memory and written in batches (200 records or 1 second) by a listener thread through the worker-style sync session, so logging never waits on the database; if the queue fills, lines are dropped and counted rather than blocking. Secrets (`Authorization`, `Cookie`, bearer tokens, and `password` / `token` / `secret` / `api_key` values) are masked before a line is queued. Messages are truncated to 4096 characters. The mechanism (`LogSink`, `QueueSinkHandler`) lives in the framework: see [Retained logging](/framework/logging).

Each row carries the Celery `task_id` and the task's `job_id` when bound through `bind_task_context`, the tenant active when the line was emitted, the request correlation id, and the record's extra attributes as JSON. `tenant_id` is a plain column (no `MultiTenantMixin`) because worker and platform lines have no tenant. The admin views show a platform admin every tenant's lines and anyone else only the active tenant's. The table is excluded from auditing, and `purge_old_executions` deletes rows past retention in the same pass as terminal executions.

The task detail page has a **Logs** tab (minimum-level filter, paginated), and `/admin/background-tasks/logs` searches across everything retained by message text, task id and level.

## Scheduling periodic work (beat)

A module schedules recurring work the same way it registers tasks — by shipping a `tasks.py` — and additionally exporting a module-level `BEAT_SCHEDULE` dict. `build_celery` merges every installed module's `BEAT_SCHEDULE` into the beat schedule at boot (identically in the web and worker processes), so `make beat` runs them alongside the built-ins:

```python
# modules/invoices/invoices/tasks.py
from celery import shared_task
from celery.schedules import crontab


@shared_task(name="invoices.generate_recurring")
def generate_recurring() -> int: ...


# Discovered by build_celery and merged into the beat schedule.
BEAT_SCHEDULE = {
    "invoices-generate-recurring-daily": {
        "task": "invoices.generate_recurring",
        "schedule": crontab(hour=6, minute=0),  # 0 6 * * *
    },
}
```

Entry values are plain Celery [beat entries](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html#entries): `schedule` accepts a number of seconds, a `crontab(...)`, or a `solar(...)`. The two built-in entry names (`background-tasks-sweep-stuck`, `background-tasks-purge-old`) are authoritative — a module reusing one is ignored with a warning.

> **Don't reach for `from celery.signals import on_after_configure`.** It's an *app-instance* signal (not a member of `celery.signals`, so the import raises), and `build_celery` runs `conf.update(...)` — which fires it — *before* `autodiscover_tasks` imports your `tasks.py`, so a handler would miss the window. The declarative `BEAT_SCHEDULE` dict above is the supported mechanism. If you need entries computed at runtime, Celery's `@app.on_after_finalize.connect` + `sender.add_periodic_task(...)` also works.

## Running workers

| Command | Use case |
|---|---|
| `make worker` | Local Celery worker against the configured broker. |
| `make beat` | Local beat scheduler (`sweep_stuck_tasks`, `purge_old_executions`, plus any beat schedules other modules add). |
| `make worker-docker` | Worker + beat services via `docker compose` — matches the prod image. |

Beat persists its schedule (`celery.beat:PersistentScheduler`) so it survives restarts.

The worker and beat read the same DB-backed settings the web process does: `scripts/run_worker.py` (and the copy `smpy new` scaffolds) calls `background_tasks.worker.runner.build_runner_celery()`, which hydrates `BackgroundTasksSettings` from the database at boot exactly as the web lifespan does. Except for the DB-only `execution_tracking` and `track_publish` fields, precedence is env → DB → default: an `SM_BG_TASKS_*` variable that is set wins over a stored value for the same field, and the database supplies everything the environment leaves unset. So an admin-edited queue or time limit reaches the worker after a restart, unless the deployment pins that field in its environment. Because the web process behaves identically, this adds no new trust boundary; still, treat write access to these settings as control of the workers.

Startup first calls `merge_host_settings()`. Its default strict mode (outside development and testing) can refuse startup if stored host settings or the session key cannot be read or initialized. Only after that succeeds does the worker load module settings: if that read fails, it logs a warning and falls back to environment/defaults. That fallback does not cover an earlier host-settings failure.

## Routing and queues

A module may ship a light `<pkg>/task_config.py`. It is read **without importing `tasks.py`**, so it must not import heavy dependencies (and does not need celery):

```python
# invoices/task_config.py
TASK_ROUTES = {"invoices.render_*": "heavy", "invoices.notify": {"queue": "mail"}}
QUEUES = {"heavy", "mail"}  # queues this module's tasks run on; default {task_default_queue}
BEAT_SCHEDULE = {...}  # optional; wins over tasks.BEAT_SCHEDULE for the same entry
```

`build_celery` merges `TASK_ROUTES` from every module in sorted package order (the first module wins a pattern clash, with a warning naming both) and sets `task_routes`; web and worker resolve identical routes. The `task_routes_override` setting (JSON `{pattern: queue-or-route-dict}`; values are restricted to queue names or dicts using only `queue`, `exchange`, `routing_key`, `priority`, and anything else is dropped with a logged error) is consulted before the module routes (Celery gets the router list `[override, modules]`, so an override glob beats a module glob or exact name), so an operator can re-route a task without a code change. The **Routes** table on the Workers admin page lists every effective pattern, its queue, and the module (or `override`) that set it.

### Running a worker for a subset of modules

A worker normally imports every module's `tasks.py`. To keep a light worker from importing a heavy module (torch, GDAL), restrict what it loads. These describe one worker process, so they are **environment variables only** (not settings fields, not stored in the database or shown in the admin UI; a stored value is ignored):

| Env var | Meaning |
|---|---|
| `SM_BG_TASKS_WORKER_QUEUES=gpu,default` | import only modules whose `QUEUES` overlap |
| `SM_BG_TASKS_INCLUDE_MODULES` | always import these packages |
| `SM_BG_TASKS_EXCLUDE_MODULES` | never import these packages (wins over everything) |

Order: exclude, then include, then the queue overlap; with all three empty every module loads. The filter covers both Celery autodiscovery and the eager beat-schedule import.

The **framework repo's** `make worker` also passes `-Q` with the normalized `SM_BG_TASKS_WORKER_QUEUES` list when it is set, restricting queue consumption. The **scaffolded app's** `make worker` does not pass `-Q`: the variable filters module imports only. To restrict consumption there too, pass the same queues explicitly, for example:

```bash
SM_BG_TASKS_WORKER_QUEUES=gpu,default uv run celery -A scripts.run_worker:celery worker -l info -Q gpu,default
```

Leave these variables unset on the web process and on beat: the web process only publishes (it needs every module's routes, which come from `task_config`, not `tasks.py`), and beat must see every schedule.

A publisher that never imported a task can still enqueue it by name: `enqueue_after_commit(db, "reports.build", report_id)` sends it with `send_task`, routed by `task_config`.

`make doctor` warns (`SM028`) when a module's `tasks.py` imports `torch`, `tensorflow`, `ultralytics`, `osgeo`, `rasterio`, `cv2` or `sklearn` at module level. Import them inside the task function instead.

## Worker tuning

Task bodies can inspect the host's configured tenancy with the public
`background_tasks.core.sync_db.worker_tenancy() -> WorkerTenancy | None` (#685).
`WorkerTenancy` is an immutable SQLModel snapshot with `multi_tenant: bool` and
`default_tenant: str | None`. It returns `None` until `set_database_url` pins a
URL, including when a URL is only available from the environment. A configured
single-tenant worker returns `multi_tenant=False`; a strict worker returns
`multi_tenant=True` and `default_tenant=None` (the default is ignored in strict
mode). In single-tenant mode, a null default means the framework's default
tenant id. Reconfiguration updates subsequent snapshots; `set_database_url(None)`
or `dispose_sync_engine()` returns the accessor to `None`. Treat unknown tenancy
as unconfigured rather than assuming single-tenant operation.

Each field defaults to `None`, which keeps Celery's own default; all require a worker restart.

| Field | Celery key |
|---|---|
| `visibility_timeout_seconds` | `broker_transport_options.visibility_timeout` |
| `worker_max_tasks_per_child` | `worker_max_tasks_per_child` |
| `worker_max_memory_per_child_kb` | `worker_max_memory_per_child` |
| `task_reject_on_worker_lost` | `task_reject_on_worker_lost` |
| `task_soft_time_limit` / `task_time_limit` | same |
| `worker_concurrency` | `worker_concurrency` |
| `SM_BG_TASKS_CELERY_OVERRIDES` (JSON object, **environment only**) | raw Celery conf keys applied last; its keys are logged at INFO. Never stored in or read from the database, and serializer / `accept_content` / `imports` / `include` / `worker_pool` / `*hijack*` / `security_*` keys are refused with a logged error |

> **Redis and long tasks.** The tasks run with `acks_late`. On a Redis broker a message not acknowledged within the visibility timeout (Celery default: 1 hour) is redelivered, so a task that runs longer than that executes twice. Set `visibility_timeout_seconds` above your longest task.

## Durable events (outbox)

`outbox_mode` defaults to `celery`: workers deliver committed rows and beat
recovers missed dispatches. Set it to `inprocess` to deliver on the web app's
async engine without a worker for durable events. `task_always_eager` also
selects `inprocess` automatically. Each web process sweeps pending rows and
expired leases every `outbox_sweep_interval_seconds` (default 5, minimum 1),
with small jitter and at most one retry per failed sweep. Shutdown cancels
and joins the sweep, then drains scheduled deliveries. Mode and interval
changes require a restart. Ordinary Celery tasks still use their configured queue.


`bus.publish` is in-process: a crash, a restart or a failing handler loses the
event. For side effects that must happen — an invoice email, a search-index
update, a call to another system — subscribe a **durable** handler and publish
durably. This module is the transport; without it `publish_durable` raises
`DurableDeliveryUnavailable`.

```python
# modules/invoices/invoices/module.py
from simple_module_core import DurableContext
from orders.contracts.events import OrderPlaced


class InvoicesModule(ModuleBase):
    def register_event_handlers(self, bus, app) -> None:
        # Before any `if app is None: return` — the worker registers with app=None.
        bus.subscribe_durable(OrderPlaced, create_invoice)


async def create_invoice(event: OrderPlaced, ctx: DurableContext) -> None:
    ctx.db.add(Invoice(order_id=event.order_id))  # commits with the delivery mark
```

```python
# in the orders service, inside the request's transaction
await bus.publish_durable(OrderPlaced(order_id=order.id, total=order.total), db)
```

How it is delivered:

- `publish_durable` writes one `background_tasks_outbox` row per durable handler
  **in the caller's session**. A rollback writes nothing, so nothing is delivered.
- After the commit, `background_tasks.dispatch_outbox(ids)` is sent to the broker.
  If that never happens (the process died between commit and publish, or the
  broker was down), the beat task `background_tasks.sweep_outbox` delivers the row
  within `outbox_sweep_interval_seconds` (5 s).
- A worker **claims** a row with one conditional `UPDATE` (`pending → running`,
  `attempts + 1`, `claim_seq + 1`, `locked_until = now + outbox_lease_seconds`);
  on Postgres the candidate select uses `FOR UPDATE SKIP LOCKED`. Two workers
  never claim the same row. A row left `running` past its lease (worker killed)
  goes back to `pending` on the next sweep, or `dead` if that was its last
  attempt.
- The handler runs as `await handler(event, ctx)` in the **scope it was
  published in**, recorded on the row (`scope`): a **tenant** publish runs in
  `tenant_context(<publisher's tenant>)`; a **platform** publish (made inside
  `all_tenants()`) runs inside `all_tenants()`, so tenant-scoped reads see
  every tenant and a write to a `MultiTenantMixin` table needs an explicit
  `tenant_context(id)`; an **unscoped** publish (no tenant bound and not inside
  `all_tenants()`: a public route such as a webhook, a request before tenant
  resolution, a beat job or ordinary task without a tenant) runs as the
  install's `default_tenant` if it has one, and otherwise with **no tenant
  bound**, so under strict isolation a tenant-scoped query fails closed exactly
  as it would have for the publisher. A platform job that means to reach every
  tenant publishes inside `all_tenants()`. The dispatching task's own tenant
  never leaks in. `ctx.attempt` starts at 1.
- **Delivery guarantees.** `ctx.db` is an `AsyncSession` that is committed **in
  the same transaction that marks the row delivered**, and that mark is fenced on
  the claim the worker holds (`claim_seq`, which unlike `attempts` is never
  reset): a handler whose lease expired and was re-run elsewhere has its whole
  session rolled back. Writes through `ctx.db` therefore land **exactly once**.
  For that to hold the handler must not commit `ctx.db` itself: a
  `ctx.db.commit()`, an `async with ctx.db.begin():` block, a commit through
  its connection (`(await ctx.db.connection()).commit()`, as Connection-based
  libraries do), or a library helper that commits raises `HandlerCommitError`
  and fails the attempt, even if the handler swallows it (flush instead if you
  need generated values). Savepoints are fine: `async with
  ctx.db.begin_nested():` (the race-safe insert idiom) releases a savepoint,
  which commits nothing, and its writes land with the delivery. Everything
  outside `ctx.db` — HTTP calls, emails, another session (even one on
  `ctx.db.bind`), a raw DBAPI `COMMIT`, a task you enqueue some other way — is
  **at-least-once**: the handler can run more than once (a retry, a worker killed
  after the side effect but before the commit), so make those steps idempotent,
  e.g. keyed on the event's id or `(event id, handler name)`.
  `ctx.db.on_commit(...)` callbacks run after the commit.
- **Timeouts.** A handler gets `outbox_handler_timeout_seconds`, by default the
  lease minus a safety margin (10 %, at least 5 s: 270 s for the default 300 s
  lease), and never more — so no run outlives its claim and overlaps the rerun a
  reclaim would start. A timeout cancels the handler and counts as a failed
  attempt (`last_error` says so) — also when the handler swallows the
  cancellation and returns late, so never catch `CancelledError` (or bare
  `BaseException`) without re-raising. Raise `outbox_lease_seconds` for slow
  handlers; setting a timeout above the lease's ceiling is refused. The timeout
  is cooperative: **handlers must not block the event loop**. A blocking call
  (`requests`, `boto3`, `time.sleep`, CPU-heavy work) cannot be interrupted, so
  it can outlive its lease and overlap a rerun; run it with
  `await asyncio.get_running_loop().run_in_executor(None, fn, ...)` or use an
  async client.
- On an exception or timeout the session rolls back and the row is retried
  `10 s × 2^(attempts-1)` (capped at 1 h) **after the failure**. After
  `outbox_max_attempts` (8) it is `dead`. A row whose handler the worker does
  not know is retried the same way, because that is usually a **rolling
  deploy**: a new web pod published for a handler an old worker does not have
  yet, and a later worker will. Rename a handler only together with `name=`,
  or its undelivered rows go `dead` once their attempts run out. A payload that
  no longer validates, or an invalid tenant id, goes `dead` straight away with
  the reason in `last_error`.
- **One clock.** Every outbox timestamp — the publisher's `next_attempt_at`,
  claims, leases, reclaims, admin retries — is read from the database
  (`clock_timestamp()` on Postgres), so clock skew between web pods and workers
  cannot make a fresh row look not-yet-due or shorten a lease. SQLite has no
  server; every process sharing the file is on one host and uses its clock.
- Delivered rows are deleted by `purge_old_executions` after `retention_days`. `dead` rows are never purged: they wait on the admin page to be retried or discarded.

Handler **names** are the delivery key — by default the handler's import path
(`invoices.module.create_invoice`); pass `name=` to `subscribe_durable` to pin it
before renaming the function. Events must be `@dataclass` classes whose fields
pydantic can put in JSON (str/int/float/bool/`Decimal`, `UUID`, `datetime`/`date`,
`Enum`, nested dataclasses, lists, dicts, `X | None`); this is checked at
`subscribe_durable`.

**Worker side.** The Celery tasks are synchronous; each dispatch runs on a
long-lived outbox event loop owned by the calling worker thread (a daemon
thread, started on first use; under `prefork` one per child, under `threads`
one per Celery thread, so concurrent deliveries in one process never share a
loop). Each loop has its own async engine on the same database URL as
`sync_db`, with a small pool (default 1 + 2 overflow: a thread delivers one row
at a time), capped by `SM_BG_TASKS_DB_POOL_SIZE` and
`SM_BG_TASKS_DB_MAX_OVERFLOW`, and the host's tenancy policy — so budget up to
three database connections per worker thread in steady state (per engine at the
defaults). Custom synchronous
Celery tasks that need async database work can use
`background_tasks.outbox.worker.run_with_worker_session(make)`, which acquires
the calling thread's `worker_session_factory()` and runs `make(factory)` on that
thread's worker loop; calling `worker_session_factory()` directly from inside
`run_on_worker_loop(...)` also resolves the running loop's cache (reusing its
engine while configuration matches, or replacing it on that same loop if
configuration changes) rather than starting a second loop thread. The worker builds
its own `EventBus` once per process by calling every installed module's
`register_event_handlers(bus, None)`.
That bus carries a durable transport too, so a durable handler can itself
`publish_durable(..., ctx.db)`: the new rows commit with the handler's delivery
and are handed to `dispatch_outbox` after that commit. A module whose
`register_event_handlers` fails without an app is logged once per worker process
(its durable events then retry until a worker that knows them delivers them, or
they go `dead`). A worker started limited to a subset of modules (queue or
module filters) still knows every module's durable handlers: the bus comes from
discovery, not from the imported `tasks.py`. Use the `prefork` or `threads`
pool: a dispatch blocks its worker thread while its outbox loop runs it, which
under `gevent`/`eventlet` would block the hub.

**Deploys.** Ship workers and web pods with the same handlers. During a rolling
deploy, events for a handler only the new code has are retried with backoff
until a new worker claims them; with the defaults a row has about 21 minutes of
attempts (8 attempts, backoff 10 s to 640 s) before it goes `dead`, so a
rollout slower than that leaves dead rows to retry from the admin page. A
removed module's undelivered rows likewise end `dead`; discard them there.

**Eager mode** (`task_always_eager`, tests and single-process dev) delivers on
the web process's own engine — no worker needed: a request's rows from its
`on_commit`, and rows written in any other session (a CLI script, a startup
hook, a durable handler's `ctx.db`) from that session's commit, as a task on
the running loop. Nothing sweeps in eager mode: a failed delivery stays
`pending` until a worker runs, or until it is retried from the admin page.

**SQLite.** A durable handler holds SQLite's single write lock from its first
write until the delivery commits; keep handlers that write short there, or
concurrent web writes wait (and fail after the 5 s busy timeout).

The admin page `/admin/background-tasks/outbox` (linked from the executions
list) shows pending, running and dead rows with their last error; dead rows can
be **retried** (back to `pending`, attempts reset; the fencing token is not) and pending or dead rows
**discarded**.

Unlike the executions screens, the outbox admin is **tenant-scoped**: a platform
admin (global `admin` role) sees every tenant's rows, while any other principal
holding `background_tasks.view`/`manage` (a tenant role granted it in the role
editor) sees and acts on only its active tenant's rows — another tenant's row id
answers 404. Outbox rows carry event payloads, hence the tighter rule.

## Routes

### Admin API

All require `background_tasks.view`; retry additionally needs `background_tasks.manage`.

| Method + path | Body / response | Notes |
|---|---|---|
| `GET /api/background_tasks/admin/executions` | `?status=&task_name=&page=&per_page=` → `TaskExecutionListResponse` | per_page max 200 |
| `GET /api/background_tasks/admin/executions/{execution_id}` | → `TaskExecutionDetail` | 404 if missing |
| `GET /api/background_tasks/admin/executions/{execution_id}/logs` | `?level=&page=&per_page=` → `LogListResponse` | the task's retained lines, newest first; `level` is a minimum |
| `GET /api/background_tasks/admin/logs` | `?q=&level=&task_id=&logger=&page=&per_page=` → `LogListResponse` | search across retained lines |
| `POST /api/background_tasks/admin/executions/{execution_id}/retry` | → `TaskExecutionDetail` | 409 unless status is `failed` or `stuck` |
| `GET /api/background_tasks/tasks/{celery_task_id}/status` | → `TaskStatusDTO` | no permission gate: owner/resource viewer in the active tenant or `background_tasks.view`; otherwise 404 |
| `GET /api/background_tasks/admin/workers` | → `WorkerSnapshot` | live ping; consumed by the `Workers` page |
| `GET /api/background_tasks/admin/outbox` | `?status=&page=&per_page=` → `OutboxListResponse` | undelivered rows (pending, running, dead) and per-status counts |
| `POST /api/background_tasks/admin/outbox/{id}/retry` | → `OutboxItem` | `manage`; 409 unless `dead`; resets attempts and dispatches after commit |
| `DELETE /api/background_tasks/admin/outbox/{id}` | 204 | `manage`; 409 for a `running` row |

### View

| Method + path | Inertia component | Permission |
|---|---|---|
| `GET /admin/background-tasks/` | `BackgroundTasks/Index` | `background_tasks.view` |
| `GET /admin/background-tasks/workers` | `BackgroundTasks/Workers` | `background_tasks.view` |
| `GET /admin/background-tasks/outbox` | `BackgroundTasks/Outbox` | `background_tasks.view` |
| `GET /admin/background-tasks/logs` | `BackgroundTasks/Logs` | `background_tasks.view` |
| `GET /admin/background-tasks/{execution_id}` | `BackgroundTasks/Detail` | `background_tasks.view` |

## Public contracts

```python
from background_tasks.contracts.events import TaskFailed, TaskRetried
from background_tasks.contracts.schemas import (
    TaskExecutionListItem,
    TaskExecutionDetail,
    TaskExecutionListResponse,
    WorkerInfo,
    WorkerSnapshot,
)
```

| Class | Purpose |
|---|---|
| `TaskFailed` (event) | Published when a task transitions to `failed` and the failure is recorded, so not for a task in `off` tracking mode (there is no row to point at). Fields: `task_execution_id`, `task_name`, `exception_type`. |
| `TaskRetried` (event) | Published when an admin retries via the UI. Fields: `original_id`, `new_id`, `task_name`. |
| `TaskExecutionListItem` | Compact row for the listing table. |
| `TaskExecutionDetail` | Full record incl. `args`, `kwargs`, `result`, `traceback`. |
| `WorkerInfo` / `WorkerSnapshot` | Live worker probe response shape. |

## Read performance

Status polling selects the progress/status DTO fields plus owner, tenant and
resource identifiers needed for authorization. It does not fetch or decode
arguments, results or tracebacks. The admin list keeps `args` and `kwargs` for
retry confirmation, but excludes results and tracebacks; the detail view still
loads the complete execution.

Pagination uses a separate exact count with the same filters, then clamps a
stale nonempty page to the last page before fetching it. Counting still scales
with matching history; page reads can stop at the requested limit. Migration
`c5d8e2f1a903` on `background_tasks@head` adds
`ix_background_tasks_task_execution_queued_order` on
`((queued_at IS NULL), queued_at DESC)`. The list orders by those expressions,
which preserve newest-first, nulls-last ordering on SQLite and PostgreSQL.
Expression indexes must be maintained by hand when reviewing autogenerated
migrations on SQLite. Apply `make migrate` before relying on this index.

## Models

`TaskExecution` (table `background_tasks_task_execution`)

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` | PK; row stays stable across the task's lifecycle |
| `celery_task_id` | `str(64)` | indexed; updated by signal handlers |
| `task_name` | `str(255)` | indexed |
| `status` | `TaskStatus` | indexed; one of `pending` `running` `success` `failed` `stuck` `revoked` `retrying` |
| `queue` | `str(64)` | default `"default"` |
| `args` / `kwargs` | JSON | |
| `result` | JSON \| `None` | |
| `traceback` | `str \| None` | |
| `exception_type` | `str(255) \| None` | |
| `worker` | `str(255) \| None` | hostname that ran it |
| `retries` | `int` | |
| `retried_from_id` | `UUID \| None` | self-FK; tracks retry chains |
| `resource_type` / `resource_id` | `str(255) \| None` | optional both-or-neither resource reference (#709) |
| `owner_user_id` | `str(64) \| None` | indexed; user whose request enqueued the task (#536) |
| `progress_current` / `progress_total` | `int \| None` | latest `heartbeat(progress=...)` report |
| `progress_message` / `progress_phase` | `str(255) \| None` / `str(64) \| None` | not audited |
| `queued_at` / `started_at` / `finished_at` / `heartbeat_at` | `datetime` | |
| audit | from `AuditMixin` | |

Composite index on `(status, queued_at)` keeps the listing snappy under load.

`OutboxMessage` (table `background_tasks_outbox`) — one row per (durable event, handler); see [Durable events](#durable-events-outbox).

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` | PK |
| `event_key` / `handler_name` | `str(255)` | `<module>.<EventClass>` and the durable handler's name |
| `payload` | JSON | the serialised event |
| `tenant_id` | `str(50) \| None` | publisher's tenant; plain column like `TaskExecution.tenant_id` |
| `status` | `str(20)` | `pending` `running` `delivered` `dead` |
| `attempts` | `int` | bumped on claim; also the claim's fencing token |
| `next_attempt_at` / `locked_until` | `datetime` | backoff and lease |
| `last_error` | `str \| None` | exception line, then the traceback's tail |
| `created_at` / `delivered_at` | `datetime` | |

## Settings

DB-backed; defaults are in `BackgroundTasksSettings`. Several are marked `requires_restart=True` because Celery reads them at process start.

| Field | Default | Notes |
|---|---|---|
| `broker_url` | `redis://localhost:6379/0` | restart required; rejected as `localhost` in production |
| `result_backend` | `redis://localhost:6379/1` | restart required; `broker_url`/`result_backend` must use a plain scheme (`redis://`, `amqp://`, `db+sqlite://`): dotted or `module:Class` names are refused because Celery imports them |
| `task_default_queue` | `"default"` | restart required |
| `task_routes_override`, tuning fields | unset | restart required; see [Routing and queues](#routing-and-queues) and [Worker tuning](#worker-tuning) |
| `task_always_eager` | `False` | runs tasks in-process (test mode) |
| `task_eager_propagates` | `True` | re-raises eager-mode errors |
| `execution_tracking` | `full` | `full`, `terminal`, `failures`, `off`; DB-only, restart required |
| `track_publish` | `True` | publish-side tracking for full mode; DB-only, restart required |
| `stuck_after_seconds` | `300` | heartbeat-staleness threshold; a task's own `stuck_after` overrides it — see [Long-running tasks](#long-running-tasks-heartbeats-and-stuck-thresholds) |
| `stuck_sweep_interval_seconds` | `60` | beat cadence for the stuck sweep |
| `purge_interval_seconds` | `86_400` | beat cadence for old-row purge |
| `retention_days` | `14` | how long to keep terminal rows; range 1-3650 |
| `outbox_max_attempts` | `8` | durable-event delivery attempts before `dead`; range 1-100 |
| `outbox_mode` | `"celery"` | restart required; `celery` or `inprocess`; eager forces `inprocess` |
| `outbox_sweep_interval_seconds` | `5` | restart required; sweep cadence in either mode; minimum 1 |
| `outbox_lease_seconds` | `300` | how long a claimed delivery may run before another worker reclaims it; range 10-86400 — keep it above your slowest durable handler |
| `outbox_handler_timeout_seconds` | unset | per-attempt handler timeout; unset means the lease minus a safety margin (10 %, at least 5 s), which is also the most it may be set to |

| `log_sink_enabled` | `False` | restart required; keep log lines in the database — see [Retained task and app logs](#retained-task-and-app-logs) |
| `log_sink_level` | `"INFO"` | restart required; lowest level kept |
| `log_retention_days` | `7` | how long to keep log lines; range 1-3650 |

For fields with `SM_BG_TASKS_*` equivalents, precedence is env → DB → default on each process start: an explicitly set environment value keeps winning over the DB. `execution_tracking` and `track_publish` are DB-only. Restart workers after changing restart-required settings; see [Running workers](#running-workers) for startup failure and fallback behavior.

With SQLite, eager tasks invoked on a running event-loop thread queue their
execution-history and heartbeat/progress writes on one background thread, in
call order. `heartbeat()` returns `True` when its write is queued. The task
body still runs inline, but history may appear shortly after the task returns;
`TaskFailed` is published after its history row commits. This lets concurrent
async requests release SQLite's write lock without freezing the loop. Shutdown
first drains queued history writes and the events they publish, then stops the
sweep and waits for pending durable deliveries. It drains history writes and
signal events again after those deliveries, before tearing down the event
transports and the database. If the writer rejects a submission during shutdown,
the caller writes synchronously instead. Eager calls without a running loop and
Postgres keep synchronous history writes.

## Permissions

| Code | Purpose |
|---|---|
| `background_tasks.view` | list + detail + worker snapshot |
| `background_tasks.manage` | retry failed / stuck tasks; retry or discard outbox rows |

## Menu

| Label | URL | Icon | Section | Group | Order | Roles |
|---|---|---|---|---|---|---|
| `Background Tasks` | `/admin/background-tasks` | `activity` | `SIDEBAR` | `Administration` | `120` | `["admin"]` |

## Beat schedule (built-in)

| Task | Schedule | What |
|---|---|---|
| `background_tasks.sweep_stuck_tasks` | every `stuck_sweep_interval_seconds` | flips `running` rows whose heartbeat is older than their task's `stuck_after` (else `stuck_after_seconds`) to `stuck` |
| `background_tasks.purge_old_executions` | every `purge_interval_seconds` | deletes terminal rows, and delivered outbox rows, older than `retention_days` |
| `background_tasks.sweep_outbox` | every `outbox_sweep_interval_seconds` | reclaims expired outbox leases and delivers every due outbox row |

Each built-in entry carries `expires` of three of its own intervals, and at least 15 minutes: a message nobody consumed by then is dropped, so a worker outage does not replay hours of sweeps on restart. The next tick does the same work. If tasks regularly wait in the queue longer than that, the sweeps expire too and never run: add workers, or route the sweeps to their own queue with `task_routes_override`. Expired outbox sweeps leave no execution row.

Retention clears retry links to expired executions before deleting them. Recent retries survive with `retried_from_id=None`; links to retained executions are unchanged. Execution, delivered outbox and log cleanup share one transaction.

`background_tasks.dispatch_outbox(ids)` is not scheduled: it is sent after each commit that wrote outbox rows.

A `background_tasks.demo_echo` task is also registered for smoke tests; not scheduled.

Other modules contribute their own periodic entries via `tasks.BEAT_SCHEDULE` — see [Scheduling periodic work (beat)](#scheduling-periodic-work-beat).

## Events

Published (and consumable from any other module):

- `TaskFailed` — fired from `task_failure` signal when an event bus is bound (web process). Workers don't fire it directly.
- `TaskRetried` — fired from the admin retry path.

## Worker introspection

`WorkerInspector` (`background_tasks/worker/inspector.py`) wraps `celery.control.inspect()`:

| Method | Returns |
|---|---|
| `snapshot()` | `WorkerSnapshot` — one round-trip ping + stats + active queues + active tasks. Sets `broker_reachable=False` and an `error` string if it can't reach the broker. |

It's synchronous; the view route calls it via `asyncio.to_thread`.

## Celery signal hooks

The table below describes full tracking with `track_publish=True`; reduced modes gate these writes as described under [Execution tracking](#execution-tracking).

Synchronous handlers in `worker/signals.py`, all bound through Celery's `signals.<name>.connect`, persisting through a separate **sync** SQLAlchemy engine (`core/sync_db.py`) so they don't have to spin up an event loop:

| Signal | What it writes |
|---|---|
| `before_task_publish` | inserts a `pending` row |
| `task_prerun` | flips to `running`, stamps `started_at` + `heartbeat_at` |
| `task_postrun` | refreshes `heartbeat_at` (between prerun and postrun, only `heartbeat()` from the task body does) |
| `task_success` | flips to `success`, stores `result`, sets `finished_at` |
| `task_failure` | flips to `failed`, stores `traceback` + `exception_type`, publishes `TaskFailed` |
| `task_retry` | flips to `retrying`, increments `retries` |
| `task_revoked` | flips to `revoked` |

Production deployments running multiple workers can write concurrently because every update keys off `celery_task_id`.

## Inertia pages

- `BackgroundTasks/Index.tsx` — paginated execution list with status / task-name filters.
- `BackgroundTasks/Detail.tsx` — full execution view with retry button (`background_tasks.manage`).
- `BackgroundTasks/Workers.tsx` — live worker dashboard.
- `BackgroundTasks/Outbox.tsx` — undelivered durable events with retry / discard.
- `BackgroundTasks/Logs.tsx` — search across retained log lines.
- Components: `ExecutionRow.tsx`, `RetryConfirmDialog.tsx`.

## Locales

Top-level keys in `background_tasks/locales/en.json`: `index`, `filters`, `status` (per-state labels), `table`, `detail`, `retry_dialog`, `toasts`, `outbox`, `logs`.

## Reading DB-backed settings in a task

Workers never run the hosting lifespan, so `FileStorageSettings()` (or any `DbBackedSettings`) built inside a task returns pydantic defaults, not what the admin UI saved. Use `background_tasks.settings_for(cls, package)`:

```python
from background_tasks import settings_for
from file_storage.core.settings import FileStorageSettings


@celery.task
def convert(file_id: int) -> None:
    cfg = settings_for(FileStorageSettings, "file_storage")
```

It reads SYSTEM-scope overrides through the worker's sync session and caches per process for 30 seconds (`ttl=0` always re-reads; `clear_settings_cache()` drops the cache). The underlying sync helper is `simple_module_db.queries.stored_settings.hydrate_settings_sync`.

## User directory and tenant memberships in a task

Tasks and durable handlers that need to resolve `user_id` values to `DirectoryUser` (email, active, verified) or filter by tenant membership do not need to build a FastAPI app. Use `worker_user_directory()` and `worker_tenant_member_ids()` from `background_tasks` (#1396) with an `AsyncSession` (such as `ctx.db` in a durable handler, not the synchronous task session):

```python
from background_tasks import worker_tenant_member_ids, worker_user_directory
from simple_module_db.scoping.tenancy import current_tenant_id


async def on_tenant_notify(event, ctx) -> None:
    """Tenant-scoped handler: require an ambient tenant and membership reader."""
    tenant_id = current_tenant_id.get()
    if tenant_id is None:
        return
    allowed = await worker_tenant_member_ids(ctx.db, tenant_id, event.user_ids)
    if allowed is None:
        # Fail closed when no membership reader is registered on a multi-tenant host.
        return
    users = await worker_user_directory(ctx.db).get_many(ctx.db, list(allowed))
    ...
```

On single-tenant installs without the `tenants` module, resolve `event.user_ids` directly via `await worker_user_directory(ctx.db).get_many(ctx.db, event.user_ids)`. Both helpers prefer the `PrincipalRegistry` bound to the supplied `AsyncSession` and fall back to the worker's cached registry (built from hydrated host settings with no FastAPI app, lifespan, or secret-key provisioning, and sharing the web app's registry in eager mode). See [User directory](../framework/user-directory.md).

## Worker database tuning

Sync task sessions and async outbox sessions inherit host pool, connect,
statement and idle-in-transaction timeouts. Sync pools default to size 2 and
overflow 3; each outbox thread's pool uses the smaller of those settings and
size 1 / overflow 2. Both recycle after 1800 seconds. Set `SM_BG_TASKS_DB_POOL_SIZE`,
`SM_BG_TASKS_DB_MAX_OVERFLOW`, `SM_BG_TASKS_DB_RECYCLE` and optionally
`SM_BG_TASKS_DB_STATEMENT_TIMEOUT_MS` to tune them; restart affected web and
worker processes afterward. In-process durable delivery reuses the app pool.
PgBouncer transaction pooling rejects timeout startup parameters; see
[database tuning](../database/tuning.md).

Retry limits belong to each task. The detail page shows the actual attempt
number; the removed module `max_retries` setting never controlled retry policy.
Old stored rows are ignored quietly.
