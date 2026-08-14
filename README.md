# TaskFlow

Task Management API with Notifications — a backend take-home assignment implemented
incrementally, phase by phase. This README reflects **Phase 1: project foundation**.

## Current Phase 1 scope

Phase 1 establishes the production-oriented skeleton the rest of the assignment builds on:

- FastAPI app with `GET /` and `GET /health`.
- Layered project structure (API, core config, db, models, schemas, services, workers).
- Pydantic Settings-based configuration, driven entirely by environment variables.
- SQLAlchemy 2.x engine/session scaffolding, ready for models but with none defined yet.
- Alembic wired up and runnable (`alembic upgrade head`), with an initial empty migration.
- Docker Compose stack: `api`, `postgres`, `redis`, wired together over the Compose network.
- Pytest + Ruff tooling, with tests for the two existing endpoints.

### Intentionally deferred (later phases)

Authentication (JWT/signup/login), the `User`/`Project`/`Task`/`Notification` models and their
CRUD endpoints, task filtering/pagination, Redis-backed caching and invalidation, Celery workers
and notification jobs, the `/metrics` endpoint, and deployment are **not** implemented yet. The
project structure is deliberately shaped so each of these can be added without restructuring.

## Architecture overview

```
app/
├── main.py            # FastAPI app assembly, router registration
├── api/routes/         # HTTP layer — one router module per resource area
├── core/                # Cross-cutting config and logging
├── db/                  # Engine, session factory, declarative base
├── models/              # SQLAlchemy ORM models (empty in Phase 1)
├── schemas/             # Pydantic request/response schemas (empty in Phase 1)
├── services/             # Business logic, kept out of route handlers
└── workers/              # Background job definitions (Celery, added in a later phase)
```

Routes stay thin and delegate to `services/`; `models/` and `schemas/` are separated so ORM
concerns never leak into the API contract. `core/config.py` centralizes all environment-derived
settings behind a single `Settings` object so nothing reads `os.environ` directly elsewhere.

## Technology stack

- **Python 3.11**, **FastAPI** for the HTTP layer.
- **PostgreSQL** via **SQLAlchemy 2.x** (`psycopg` v3 driver) and **Alembic** for migrations.
- **Redis** — provisioned from Phase 1 onward; caching logic lands in a later phase.
- **Pydantic Settings** for configuration.
- **Pytest** + **httpx** (via `fastapi.testclient`) for tests, **Ruff** for lint.
- **Docker** / **Docker Compose** for local infrastructure.

## Local development (without Docker)

Requires Python 3.11+ and a local PostgreSQL/Redis, or point `DATABASE_URL`/`REDIS_URL` at ones
you already have running.

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

pip install -e ".[dev]"

cp .env.example .env          # then edit DATABASE_URL/REDIS_URL to point at localhost
```

Run the app:

```bash
uvicorn app.main:app --reload
```

- API: http://localhost:8000
- Interactive docs: http://localhost:8000/docs

## Docker setup

Brings up the API, PostgreSQL, and Redis together:

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Docs: http://localhost:8000/docs

Inside the Compose network, the API reaches PostgreSQL and Redis via the service names
`postgres` and `redis` (not `localhost`) — see `docker-compose.yml`'s `DATABASE_URL`/`REDIS_URL`
overrides for the `api` service.

## Environment variables

See `.env.example` for the full list with placeholder values. Highlights:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `production` etc. |
| `DATABASE_URL` | SQLAlchemy connection string (psycopg v3 driver) |
| `REDIS_URL` | Redis connection string |
| `JWT_SECRET_KEY` / `JWT_ALGORITHM` / `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | Reserved for the authentication phase |

No real secrets are committed; `.env` is gitignored and `.env.example` only holds placeholders.

## Running migrations

```bash
alembic upgrade head
```

Phase 1 ships one empty migration (no models exist yet) so the migration path is proven end to
end before real tables are added.

## Running tests

```bash
pytest
```

Covers `GET /` and `GET /health` today. The test structure (`tests/conftest.py` providing a
shared `TestClient`) is set up to grow into database integration tests, authorization tests,
cache tests, and background-job tests in later phases.

## Running linting

```bash
ruff check .
```

## Assumptions made in Phase 1

- No business models are needed yet to validate the database/migration infrastructure, so the
  initial Alembic migration is intentionally empty, per the assignment's own guidance for this
  case.
- `GET /health` currently only confirms the API process is up; it's structured as a list of
  named checks so DB/Redis checks can be appended in a later phase without changing its shape or
  response contract.
- `psycopg` (v3, binary) was chosen over `psycopg2` as it's the actively developed driver with
  first-class SQLAlchemy 2.x support and no separate system build dependencies.

## What's next (Phase 2+)

Authentication, `Project`/`Task`/`Notification` models and CRUD, authorization boundaries, task
filtering + pagination, Redis-backed `/tasks` caching with invalidation, Celery-based notification
jobs, `/metrics`, CI pipeline, and deployment.
