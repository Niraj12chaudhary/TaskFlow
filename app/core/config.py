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

    jwt_secret_key: str = "change-me-to-a-random-secret"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
