"""BackgroundTasks module — Celery + Redis task queue with admin UI."""

from typing import TYPE_CHECKING, Any

from background_tasks.core.constants import SM_TRACKING_HEADER
from background_tasks.core.tracking import TrackingMode
from background_tasks.executions.after_commit import enqueue_after_commit
from background_tasks.worker.log_context import (
    bind_task_context,
    get_log_context,
    install_log_filter,
)
from background_tasks.worker.task_resource import with_task_resource

if TYPE_CHECKING:
    from background_tasks.worker.principals import (
        worker_tenant_member_ids,
        worker_user_directory,
    )
    from background_tasks.worker.settings import settings_for
    from background_tasks.worker.task_heartbeat import heartbeat

_LAZY_HEARTBEAT = "heartbeat"
_LAZY_SETTINGS = "settings_for"
_LAZY_USER_DIRECTORY = "worker_user_directory"
_LAZY_TENANT_MEMBERS = "worker_tenant_member_ids"


def __getattr__(name: str) -> Any:
    if name == _LAZY_HEARTBEAT:
        from background_tasks.worker.task_heartbeat import heartbeat

        return heartbeat
    if name == _LAZY_SETTINGS:
        from background_tasks.worker.settings import settings_for

        return settings_for
    if name == _LAZY_USER_DIRECTORY:
        from background_tasks.worker.principals import worker_user_directory

        return worker_user_directory
    if name == _LAZY_TENANT_MEMBERS:
        from background_tasks.worker.principals import worker_tenant_member_ids

        return worker_tenant_member_ids
    raise AttributeError(name)


__all__ = [
    "SM_TRACKING_HEADER",
    "TrackingMode",
    "bind_task_context",
    "enqueue_after_commit",
    "get_log_context",
    "heartbeat",
    "install_log_filter",
    "settings_for",
    "with_task_resource",
    "worker_tenant_member_ids",
    "worker_user_directory",
]
