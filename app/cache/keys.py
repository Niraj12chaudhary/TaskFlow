import uuid
from datetime import UTC, datetime

from app.schemas.task import TaskFilters

# Bump this if the cached response shape (TaskListResponse) or the query
# semantics behind it ever change -- every key built after the bump is
# automatically a fresh miss, with no need to touch old entries (they just
# age out via TTL).
CACHE_KEY_VERSION = "v1"

_NONE = "none"


def _format_datetime(value: datetime | None) -> str:
    if value is None:
        return _NONE
    # due_date_from/due_date_to are already required to be timezone-aware
    # (see app/api/routes/tasks.py::get_task_filters), but two different
    # string forms of the same instant (e.g. "...Z" vs "...+00:00") could
    # otherwise produce different key strings. Normalizing to UTC first
    # makes the key canonical: the same instant always maps to the same key
    # regardless of how the client expressed the offset.
    return value.astimezone(UTC).isoformat()


def build_task_list_cache_key(user_id: uuid.UUID, filters: TaskFilters) -> str:
    """Deterministic cache key for one user's one GET /tasks query variant.

    Fields are encoded in a fixed order (version, user, then each filter,
    then pagination) so identical inputs always produce an identical key.
    The user segment is what guarantees two different users' cache entries
    can never collide -- even with byte-identical filters, User A and User B
    always get different keys, so a cache lookup can never return one user's
    data to another.
    """
    status_part = filters.status.value if filters.status is not None else _NONE
    assignee_part = str(filters.assignee_id) if filters.assignee_id is not None else _NONE
    return (
        f"taskflow:{CACHE_KEY_VERSION}:tasks:user:{user_id}"
        f":status:{status_part}"
        f":assignee:{assignee_part}"
        f":from:{_format_datetime(filters.due_date_from)}"
        f":to:{_format_datetime(filters.due_date_to)}"
        f":page:{filters.page}"
        f":size:{filters.page_size}"
    )


def task_list_index_key(user_id: uuid.UUID) -> str:
    """Tracks every task-list cache key written for this user, so
    invalidation (app/cache/task_cache.py::invalidate_user_task_cache) can
    delete precisely the entries that exist for that user via SMEMBERS+DEL,
    without ever scanning the keyspace (no KEYS/SCAN)."""
    return f"taskflow:{CACHE_KEY_VERSION}:tasks:index:user:{user_id}"
