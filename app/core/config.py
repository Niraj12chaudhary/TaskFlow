from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_name: str = "TaskFlow"

    database_url: str = "postgresql+psycopg://taskflow:taskflow@localhost:5432/taskflow"

    redis_url: str = "redis://localhost:6379/0"
    # TTL for cached GET /tasks responses. Explicit invalidation (see
    # app/cache/task_cache.py) is the primary consistency mechanism; this is
    # a safety net bounding how long a cache entry could serve stale data if
    # invalidation were ever missed (e.g. a mutation that bypassed the API).
    task_list_cache_ttl_seconds: int = 60

    # Same Redis server as REDIS_URL (no second Redis deployment), but a
    # different logical DB (1, vs. the app cache's 0) so a cache flush can't
    # also wipe pending/in-flight Celery broker state, and vice versa. A
    # distinct setting rather than deriving it from redis_url by string
    # manipulation, so it's independently overridable and unambiguous.
    celery_broker_url: str = "redis://localhost:6379/1"
    # How often Celery Beat runs the overdue-task scan. Config-driven rather
    # than hardcoded in the schedule so it can be tuned per environment.
    celery_overdue_scan_interval_seconds: int = 60

    jwt_secret_key: str = "change-me-to-a-random-secret"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
