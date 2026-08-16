import logging
import uuid

from app.cache.keys import build_task_list_cache_key, task_list_index_key
from app.cache.redis import safe_delete, safe_expire, safe_get, safe_sadd, safe_set, safe_smembers
from app.core.config import get_settings
from app.schemas.task import TaskFilters, TaskListResponse

logger = logging.getLogger(__name__)


def get_cached_task_list(
    user_id: uuid.UUID, filters: TaskFilters
) -> tuple[str, TaskListResponse | None]:
    """Cache-aside read. Returns the cache key (so a miss can be written back
    to the same key) and the cached response, or None on a miss or any
    Redis/deserialization failure -- callers always fall back to Postgres."""
    key = build_task_list_cache_key(user_id, filters)
    raw = safe_get(key)
    if raw is None:
        logger.debug("task list cache miss key=%s", key)
        return key, None

    try:
        response = TaskListResponse.model_validate_json(raw)
    except ValueError:
        logger.warning("task list cache entry unparseable, treating as miss key=%s", key)
        return key, None

    logger.debug("task list cache hit key=%s", key)
    return key, response


def set_cached_task_list(user_id: uuid.UUID, key: str, response: TaskListResponse) -> None:
    """Writes the response computed from Postgres into Redis. Called only
    after the database query has already succeeded -- never write a cache
    entry speculatively before the data it represents is known-good."""
    ttl = get_settings().task_list_cache_ttl_seconds
    safe_set(key, response.model_dump_json(), ttl)

    index_key = task_list_index_key(user_id)
    safe_sadd(index_key, key)
    # Refresh the index's own TTL on every write so it stays alive at least
    # as long as its most recent member, without living forever for a user
    # who reads /tasks but never mutates anything again (see README).
    safe_expire(index_key, ttl)
    logger.debug("task list cache set key=%s ttl=%ss", key, ttl)


def invalidate_user_task_cache(user_id: uuid.UUID) -> None:
    """Deletes every cached GET /tasks variant for one user.

    A single task mutation can affect an unbounded number of cached
    query/pagination variants (status filter, assignee filter, date-range
    filter, every page of each) -- rather than guess which ones, every write
    is tracked in this user's index set, and invalidation deletes all of
    them plus the index itself. See "Which users need invalidation" in the
    README: only the project owner can ever see a task via GET /tasks (an
    assignee who isn't the owner has no cached view of it at all), so
    invalidating this one user's namespace is always correct and sufficient
    -- create, update (including reassignment), and delete all call this
    with the task's project's owner_id.
    """
    index_key = task_list_index_key(user_id)
    members = safe_smembers(index_key)
    if members:
        safe_delete(*members)
    safe_delete(index_key)
    logger.debug("task list cache invalidated user=%s entries=%d", user_id, len(members))
