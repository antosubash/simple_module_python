# Retained logging

`simple_module_hosting.observability.log_sinks` lets a module keep log lines somewhere durable
without putting that work on the logging call. The `background_tasks` module
ships the database sink; any module can add another.

## The sink protocol

```python
class LogSink(Protocol):
    def emit_batch(self, records: Sequence[logging.LogRecord]) -> None: ...
```

`emit_batch` runs on a background thread, never in a request, and receives
records that have already been redacted. Raising is allowed: the batch is
counted in `QueueSinkHandler.failed_batches`, a warning is logged, and the
records are lost.

## Installing one

```python
from simple_module_hosting.observability.log_sinks import install_sink, uninstall_sink

handler = install_sink(MySink(), level=logging.INFO)  # attaches to the root logger
...
uninstall_sink(handler)  # detaches and flushes
```

`QueueSinkHandler` is a `logging.handlers.QueueHandler` plus a listener thread:

| Behaviour | Detail |
|---|---|
| Batching | up to 200 records, or whatever arrived within 1 second |
| Bounded | 10,000 queued records; when full a record is dropped and counted in `handler.dropped`. Logging never blocks and cannot deadlock on a slow sink |
| Level | `level` is a threshold on the handler; the logger it is attached to must also pass the record (a root logger at `WARNING` never offers `INFO` lines) |
| Self-exclusion | records from `simple_module_hosting.observability.log_sinks` and `sqlalchemy.*` are skipped, so a database sink cannot log about itself |
| Correlation | `record.correlation_id` is filled from the request context when unset |

Handler filters run on the emitting thread, where the request or task context
is bound. Add a filter to the handler (as `background_tasks` does for the task
id and the tenant) to capture context; the listener thread cannot see it.

## Redaction

`redact(text)` and `redact_record(record)` mask `Authorization`,
`Proxy-Authorization`, `Cookie` and `Set-Cookie` values, bearer tokens, and the
value of any `key=value` / `"key": "value"` whose key contains `password`,
`passwd`, `token`, `secret` or `api_key`. Extra attributes whose *name*
matches are replaced outright. `QueueSinkHandler` redacts a copy of the record
before queueing it, so the original, shared with every other handler, is never
changed. Redaction is pattern-based: it cannot recognise a secret that is
logged without a label.

## Database sink

See [Retained task and app logs](/modules/background_tasks#retained-task-and-app-logs)
for the table, settings, retention and the admin screens.

## Execution context (`sm_context`)

`simple_module_core.runtime.context` provides an immutable-on-write,
`ContextVar`-backed execution context (`sm_context`) scoped per HTTP request by
`CorrelationIdMiddleware` and per Celery task / durable outbox delivery by
`background_tasks`:

- **`public` bag** (`sm_context.put(key, value)`): bounded primitive metadata
  (`str | int | float | bool`, up to 32 keys / 4 KiB serialized JSON). Scrubbed
  through `is_sensitive_key()` and `scrub_text()` before being emitted to
  `JsonFormatter`, retained log sinks, Sentry (`contexts.execution`), Celery
  headers (`sm_context`), and durable `OutboxMessage` rows.
- **`hidden` bag** (`sm_context.put_hidden(key, value)`): strictly in-memory
  per execution. Never serialized to logs, Sentry, Celery headers, or outbox
  rows.
- **Read-only authority projections**: `sm_context.tenant_id`,
  `sm_context.user_id`, `sm_context.all_tenants`, and
  `sm_context.correlation_id` read their authoritative `ContextVar`s directly.
  Writing reserved authority keys (`tenant_id`, `user_id`, `all_tenants`,
  `correlation_id`, `sm_tenant_id`, `sm_owner_id`) raises `ValueError`, and
  incoming Celery/outbox context headers never override tenant or owner
  validation.

```python
from simple_module_core.runtime.context import sm_context

sm_context.put("batch_id", "batch-42")
sm_context.put_hidden("raw_token", token_obj)
```

## Per-request memoization (`@request_once`)

`simple_module_core.runtime.memo.request_once` memoizes an `async` function for
the lifetime of the active request scope (`request_memo_scope()`), deduplicating
concurrent in-flight calls (such as `asyncio.gather`) for the same key.

- Every entry is keyed on `(tenant_id, all_tenants, user_id, fn, args_key)`, so
  switching `tenant_context(...)`, entering `all_tenants()`, or changing the
  active `user_id` (for example to anonymous or another user) mid-request never
  returns stale cached values. Role or permission changes that keep the same
  `user_id` still hit the cached entry.
- Outside an active request scope (unit tests, Celery workers, CLI commands),
  `@request_once` is a no-op so state never bleeds across executions.
- Never cache `AsyncSession` objects or mutable ORM instances; return
  primitives, immutable DTOs, or frozen dataclasses.

```python
from simple_module_core.runtime.memo import request_once


@request_once
async def load_plan_limits(plan_slug: str) -> tuple[int, int]: ...
```
