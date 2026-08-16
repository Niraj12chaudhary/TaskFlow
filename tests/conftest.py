from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

# Import models so they're registered on Base.metadata before create_all.
import app.models  # noqa: F401
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app


def _test_database_url() -> str:
    base_url = get_settings().database_url
    root, _, db_name = base_url.rpartition("/")
    return f"{root}/{db_name}_test"


def _ensure_database_exists(url: str) -> None:
    # CREATE DATABASE cannot run inside a transaction block, hence autocommit;
    # connecting to the "postgres" maintenance database since the target
    # database may not exist yet.
    root, _, db_name = url.rpartition("/")
    admin_engine = create_engine(f"{root}/postgres", isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": db_name}
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    admin_engine.dispose()


TEST_DATABASE_URL = _test_database_url()
_ensure_database_exists(TEST_DATABASE_URL)

engine = create_engine(TEST_DATABASE_URL, future=True)
# Tests run against the model definitions directly (not the migration chain)
# so schema drift between models and migrations doesn't mask test failures.
Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)

TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


@pytest.fixture
def db_session() -> Generator[Session, None, None]:
    """Each test runs inside an outer transaction that's rolled back
    afterward, so tests never see each other's data and never touch a
    developer's real database.

    Application code under test calls session.commit()/rollback() (e.g. on a
    duplicate-email IntegrityError), which would normally end the outer
    transaction early. To prevent that, the session actually runs inside a
    SAVEPOINT nested within the outer transaction, and the SAVEPOINT is
    restarted every time the session's transaction ends -- the standard
    SQLAlchemy pattern for this. See:
    https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites
    """
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = TestingSessionLocal(bind=connection)
    session.begin_nested()

    @event.listens_for(session, "after_transaction_end")
    def _restart_savepoint(sess: Session, trans: object) -> None:
        if not connection.in_nested_transaction():
            connection.begin_nested()

    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def signup(client: TestClient, email: str = "user@example.com", password: str = "password123"):
    return client.post("/auth/signup", json={"email": email, "password": password})


def login(client: TestClient, email: str = "user@example.com", password: str = "password123"):
    return client.post("/auth/login", json={"email": email, "password": password})


def auth_headers(
    client: TestClient, email: str = "user@example.com", password: str = "password123"
) -> dict[str, str]:
    signup(client, email, password)
    token = login(client, email, password).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def create_project(client: TestClient, headers: dict[str, str], name: str = "Project") -> str:
    response = client.post("/projects", json={"name": name}, headers=headers)
    return response.json()["id"]


def create_task(
    client: TestClient, headers: dict[str, str], project_id: str, **overrides: object
) -> dict:
    payload = {"title": "Task"} | overrides
    response = client.post(f"/projects/{project_id}/tasks", json=payload, headers=headers)
    return response.json()
