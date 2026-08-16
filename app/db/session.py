from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Generator[Session, None, None]:
    """For FastAPI request handlers -- one session per request, scoped by
    the framework's dependency lifecycle."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """For code outside FastAPI's request lifecycle -- Celery tasks, in this
    codebase -- which must not reuse a request-scoped session (there isn't
    one) and must guarantee the session is closed even if the task raises.
    Calling code is still responsible for its own commit(s); this only
    guarantees rollback-on-exception and always-close, mirroring the
    "create session -> execute -> commit/rollback -> close" lifecycle each
    Celery task follows.

    `SessionLocal` is looked up as a module global at call time (not bound
    at import time), so tests can point it at a transaction-scoped session
    factory the same way app/cache/redis.py's client is monkeypatched --
    see tests/conftest.py.
    """
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
