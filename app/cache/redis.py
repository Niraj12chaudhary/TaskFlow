import logging

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_settings = get_settings()

# A single shared client/connection pool for the process -- mirrors
# app/db/session.py's module-level `engine`. redis-py opens sockets lazily
# per command and returns them to the pool afterward, so constructing this
# doesn't hold a connection open; no explicit "connect" step is needed.
# Short timeouts keep a down/unreachable Redis from making every request
# hang -- Redis is a cache, not the source of truth (see the safe_* wrappers
# below), so a slow failure here would be worse than no cache at all.
redis_client: redis.Redis = redis.Redis.from_url(
    _settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
)


def close_redis_client() -> None:
    redis_client.close()


# Every wrapper below catches redis.RedisError (the base class for
# connection errors, timeouts, etc.) and degrades to a no-op/miss rather
# than propagating -- callers (app/cache/task_cache.py) never need their own
# try/except, and a Redis outage can never turn into a 500 for a request
# that only needed Postgres.


def safe_get(key: str) -> str | None:
    try:
        return redis_client.get(key)
    except redis.RedisError:
        logger.warning("redis GET failed for key=%s; falling back to database", key, exc_info=True)
        return None


def safe_set(key: str, value: str, ttl_seconds: int) -> None:
    try:
        redis_client.set(key, value, ex=ttl_seconds)
    except redis.RedisError:
        logger.warning(
            "redis SET failed for key=%s; response will not be cached", key, exc_info=True
        )


def safe_sadd(key: str, member: str) -> None:
    try:
        redis_client.sadd(key, member)
    except redis.RedisError:
        logger.warning("redis SADD failed for key=%s", key, exc_info=True)


def safe_expire(key: str, ttl_seconds: int) -> None:
    try:
        redis_client.expire(key, ttl_seconds)
    except redis.RedisError:
        logger.warning("redis EXPIRE failed for key=%s", key, exc_info=True)


def safe_smembers(key: str) -> set[str]:
    try:
        return redis_client.smembers(key)
    except redis.RedisError:
        logger.warning("redis SMEMBERS failed for key=%s", key, exc_info=True)
        return set()


def safe_delete(*keys: str) -> None:
    if not keys:
        return
    try:
        redis_client.delete(*keys)
    except redis.RedisError:
        logger.warning(
            "redis DELETE failed for %d key(s); cache invalidation incomplete",
            len(keys),
            exc_info=True,
        )
