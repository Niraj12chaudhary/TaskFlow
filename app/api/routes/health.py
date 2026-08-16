import logging
from collections.abc import Callable

from fastapi import APIRouter
from sqlalchemy import text

import app.cache.redis as redis_cache
from app.db.session import engine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])

# Each check returns (component_name, is_healthy).
HealthCheck = Callable[[], tuple[str, bool]]


def _api_check() -> tuple[str, bool]:
    return "api", True


def _database_check() -> tuple[str, bool]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "database", True
    except Exception:
        logger.warning("health check: database unreachable", exc_info=True)
        return "database", False


def _redis_check() -> tuple[str, bool]:
    # Accessed as a module attribute (redis_cache.redis_client), not
    # imported by name, so this picks up the client tests monkeypatch onto
    # app.cache.redis.redis_client -- same reasoning as the safe_* wrappers
    # in that module.
    try:
        redis_cache.redis_client.ping()
        return "redis", True
    except Exception:
        logger.warning("health check: redis unreachable", exc_info=True)
        return "redis", False


_CHECKS: list[HealthCheck] = [_api_check, _database_check, _redis_check]


@router.get("/health")
def health_check() -> dict[str, object]:
    """Always returns 200 -- this is a liveness signal ("is the API process
    up and able to respond"), not a readiness gate. A transient database or
    Redis blip must not make an orchestrator conclude the API container
    itself is dead and restart it; that would turn a brief dependency
    hiccup into an actual outage. Dependency health is still reported in
    the response body (`components`) for operators/monitoring to see --
    it's just not encoded as the HTTP status.
    """
    components = dict(check() for check in _CHECKS)
    healthy = all(components.values())
    return {
        "status": "ok" if healthy else "degraded",
        "components": components,
    }
