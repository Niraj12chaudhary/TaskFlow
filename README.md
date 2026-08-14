# TaskFlow

Task Management API with Notifications — a backend take-home assignment implemented
incrementally, phase by phase. This README reflects **Phase 1 (project foundation)** and
**Phase 2 (domain models, authentication, project CRUD/authorization)**.

## Phase status

- **Phase 1 — done.** Project foundation: layered structure, config, DB/session scaffolding,
  Alembic, Docker Compose, `GET /`, `GET /health`.
- **Phase 2 — done.** `User`/`Project`/`Task`/`Notification` models and relationships, JWT
  authentication (signup/login/current-user), full Project CRUD, and per-owner authorization.
- **Not yet implemented:** Task CRUD/filtering, Redis-backed caching, Celery notification jobs,
  `/metrics`, CI pipeline, deployment. See "What's next" at the bottom.

## Architecture overview

```
app/
├── main.py              # FastAPI app assembly, router registration
├── api/
│   ├── deps.py            # Shared request dependencies (get_current_user)
│   └── routes/             # HTTP layer — one router module per resource area
│       ├── auth.py           # signup / login / me
│       └── projects.py       # project CRUD
├── core/
│   ├── config.py          # Pydantic Settings
│   ├── logging.py
│   └── security.py        # password hashing, JWT issue/verify
├── db/                   # Engine, session factory, declarative base
├── models/                # SQLAlchemy ORM models (User, Project, Task, Notification)
├── schemas/                # Pydantic request/response schemas
├── services/                # Business logic, kept out of route handlers
└── workers/                  # Background job definitions (Celery, added in a later phase)
```

Routes stay thin: they authenticate (via `Depends(get_current_user)`), then delegate to
`services/`. `models/` and `schemas/` are separated so ORM concerns never leak into the API
contract — response models are built from explicit `UserRead`/`ProjectRead` schemas, never
returned SQLAlchemy objects. `core/config.py` centralizes all environment-derived settings behind
a single `Settings` object so nothing reads `os.environ` directly elsewhere.

The flow for an authenticated, authorized request looks like:

```
Route → get_current_user (JWT) → service (ownership check + business logic) → SQLAlchemy → Postgres
```

There's no repository abstraction layer between services and SQLAlchemy — with four models and
straightforward queries, an extra layer would be indirection without payoff. Services call
SQLAlchemy directly.

## Technology stack

- **Python 3.11**, **FastAPI** for the HTTP layer.
- **PostgreSQL** via **SQLAlchemy 2.x** (`psycopg` v3 driver) and **Alembic** for migrations.
- **Redis** — provisioned since Phase 1; caching logic lands in a later phase.
- **Pydantic Settings** for configuration; **email-validator** for `EmailStr` validation.
- **Argon2** (`argon2-cffi`) for password hashing, **PyJWT** for access tokens.
- **Pytest** + **httpx** (via `fastapi.testclient`) for tests, **Ruff** for lint.
- **Docker** / **Docker Compose** for local infrastructure.

## Local development (without Docker)

Requires Python 3.11+ and a local PostgreSQL/Redis, or point `DATABASE_URL`/`REDIS_URL` at ones
you already have running (no SQLite, per the assignment).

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
| `JWT_SECRET_KEY` / `JWT_ALGORITHM` / `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | JWT signing config used by `core/security.py` |
| `API_HOST_PORT` / `POSTGRES_HOST_PORT` / `REDIS_HOST_PORT` | Host-side port overrides for `docker compose` (default 8000/5432/6379); container-to-container traffic always uses the service names/internal ports and is unaffected |

No real secrets are committed; `.env` is gitignored and `.env.example` only holds placeholders.

## Database schema

Four tables, all with UUID primary keys (client-generated via `uuid.uuid4`, no `pgcrypto`
extension required):

```
users            projects              tasks                  notifications
─────            ────────              ─────                  ─────────────
id (pk)          id (pk)               id (pk)                id (pk)
email (unique)   name                  project_id (fk→projects, CASCADE)
password_hash    description           title                  user_id (fk→users, CASCADE)
created_at       owner_id (fk→users,   description             task_id (fk→tasks, CASCADE)
updated_at         CASCADE)            status (enum, indexed)  type (enum)
                 created_at            assignee_id (fk→users,  message
                 updated_at              SET NULL, indexed)    created_at (indexed)
                                       due_date (indexed)
                                       created_at / updated_at
```

**Relationships:** `User 1→N Project` (owner), `Project 1→N Task`, `User 1→N Task` (assignee,
nullable), `User 1→N Notification` (recipient), `Task 1→N Notification`.

**Deletion behavior** (enforced at the database level via `ondelete`, not just in application
code):

- Deleting a **user** cascades to their **owned projects** — a user's projects are that user's
  data.
- Deleting a **project** cascades to its **tasks** — a task cannot outlive its project.
- Deleting a **task's assignee** sets `assignee_id` to `NULL` rather than deleting the task — the
  task belongs to the project, not to whoever happens to be assigned; unassigning is the correct
  behavior, not deletion.
- Deleting a **task** cascades to its **notifications** — a notification about a nonexistent task
  is meaningless.
- Deleting a **user** also cascades to **notifications addressed to them**.

**Indexing decisions:** every foreign key is indexed (`owner_id`, `project_id`, `assignee_id`,
`user_id`, `task_id` on notifications). `Task.status`, `Task.assignee_id`, and `Task.due_date` are
indexed because the assignment explicitly requires `GET /tasks` to filter by status, assignee, and
due-date range in a later phase. `Notification.created_at` is indexed since a notifications list
is almost certainly ordered by recency. No composite indexes were added yet — the actual query
shapes (e.g. does task filtering scope by project first?) aren't implemented until the Task
phase, and a composite index chosen before that exists is a guess. Revisit once that endpoint's
real query patterns are known.

**Enums enforced at the database level:** `Task.status` (`todo` / `in_progress` / `done`) and
`Notification.type` (`task_overdue` / `task_reassigned`, extensible later via
`ALTER TYPE ... ADD VALUE`) are native Postgres `ENUM` types, not just application-level
validation — an invalid value is rejected by Postgres itself.

## Authentication

JWT bearer tokens (`HTTPBearer`), not session cookies — the API is stateless and this keeps the
door open for non-browser clients without CSRF-token plumbing.

```
Signup (POST /auth/signup)          Login (POST /auth/login)
  validate input                      look up user by (normalized) email
  normalize + lowercase email         verify password (Argon2)
  hash password (Argon2)              issue JWT (sub=user id, exp=now+expiry)
  create User row                     return { access_token, token_type }
  return UserRead (no password)
```

- **Password hashing:** Argon2 via `argon2-cffi` (`app/core/security.py`), chosen over bcrypt as
  the more actively-recommended default today (winner of the Password Hashing Competition, no
  73-byte input truncation footgun). Hashing/verification is centralized in one module — no route
  hashes or compares passwords itself.
- **JWT:** `PyJWT`, HMAC-signed with `JWT_SECRET_KEY` from settings (never hardcoded), algorithm
  and expiry also config-driven. `create_access_token`/`decode_access_token` are the only two
  functions that touch tokens.
- **Current-user dependency:** `app/api/deps.py::get_current_user` extracts the bearer token,
  decodes it, and loads the `User` row — reused via `Depends()` everywhere authentication is
  required, rather than duplicated per route. An invalid, expired, or missing token returns `401`
  with a `WWW-Authenticate: Bearer` header; the endpoint handler never sees an unauthenticated
  request.
- **Email normalization:** emails are lowercased/trimmed once, in the Pydantic schema layer
  (`UserCreate`/`UserLogin`), before they ever reach the service or the unique constraint — so a
  plain `UNIQUE` index on `email` is sufficient; no `lower(email)` functional index is needed.
- **Duplicate signup under race:** the DB's `UNIQUE` constraint is the actual source of truth;
  `create_user` catches the resulting `IntegrityError` and returns `409` even if two signups for
  the same email land concurrently (the pre-check `get_user_by_email` alone can't guarantee this).
- Passwords and password hashes are never logged, and never appear in any response schema —
  `UserRead` only exposes `id`, `email`, `created_at`.

## Authorization

The assignment requires authorization, not just authentication: a user must not be able to view
or edit another user's project. This is enforced in one place —
`app/services/project_service.py::get_owned_project` — rather than repeated in every route
handler:

```python
stmt = select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
```

If no row matches — because the project doesn't exist, *or* because it exists but belongs to
someone else — the caller gets a **404**, not a **403**. This is deliberate: returning `403` for
another user's project would confirm to the caller that the ID is valid, letting them enumerate
other users' project IDs one status code at a time. `404` reveals nothing about whether the
resource exists. Every project route (`GET`/`PATCH`/`DELETE` `/projects/{id}`) goes through this
one function, so the policy can't drift between endpoints.

## API endpoints

| Method | Path | Auth required | Notes |
|---|---|---|---|
| GET | `/` | no | Phase 1 |
| GET | `/health` | no | Phase 1 |
| POST | `/auth/signup` | no | `409` on duplicate email |
| POST | `/auth/login` | no | `401` on bad credentials |
| GET | `/auth/me` | yes | current user, no password fields |
| POST | `/projects` | yes | create |
| GET | `/projects` | yes | list caller's own projects only |
| GET | `/projects/{id}` | yes | `404` if not found/not owned |
| PATCH | `/projects/{id}` | yes | partial update, `404` if not found/not owned |
| DELETE | `/projects/{id}` | yes | `204`, `404` if not found/not owned |

Interactive docs (request/response schemas, auth requirement, status codes) are at `/docs`,
generated directly from the FastAPI routes and Pydantic schemas — nothing here is hand-maintained
separately from the code.

## Running migrations

```bash
alembic upgrade head
```

Phase 2 adds one migration on top of Phase 1's empty one, creating `users`, `projects`, `tasks`,
`notifications` with their constraints and indexes. Verified against a clean database (fresh
volume) and round-tripped with `alembic downgrade -1` then `alembic upgrade head` again — the
downgrade explicitly drops the two Postgres `ENUM` types it creates (`task_status`,
`notification_type`), since dropping a table does not drop the enum type backing its column, and
autogenerate doesn't add that automatically.

## Running tests

```bash
pytest
```

Tests run against a **real PostgreSQL database**, not SQLite or mocks — the assignment
disallows SQLite, and the whole point of testing constraints/cascades is that they only exist in
Postgres. `tests/conftest.py`:

- Derives a `<database>_test` database from `DATABASE_URL` and creates it if missing (a Postgres
  server must be reachable — e.g. `docker compose up -d postgres` — before running `pytest`).
- Rebuilds the schema from the current SQLAlchemy models (`Base.metadata.drop_all`/`create_all`)
  at session start, independent of the Alembic migration chain, so model/test drift can't hide
  behind a stale migration.
- Wraps each test in an outer transaction that's rolled back afterward, so tests never see each
  other's data and never touch a developer's real database. Because application code itself calls
  `session.commit()`/`rollback()` (e.g. the duplicate-email path), the session actually runs
  inside a `SAVEPOINT` that's automatically restarted after each commit/rollback — the standard
  SQLAlchemy pattern for this — so an inner commit can't collapse the outer test-isolation
  transaction.

Coverage: password hashing/verification, JWT round-trip and tampering, signup (success, duplicate,
case-insensitive duplicate, email normalization), login (success, wrong password, unknown email),
`/auth/me` (missing/invalid/valid token, no password in response), project CRUD, and — the
authorization boundary specifically — two users, one creates a project, the other is denied
`GET`/`PATCH`/`DELETE` on it (`404`) while the owner retains full access. Plus model-level tests
for cascade/`SET NULL` deletion behavior and the `UNIQUE`/enum constraints.

## Running linting

```bash
ruff check .
```

`B008` (flagging `Depends(...)` in argument defaults) is disabled project-wide — it's FastAPI's
documented, idiomatic dependency-injection pattern, not the mutable-default-argument bug the rule
exists to catch.

## Security decisions

- **Argon2, not bcrypt** — see "Authentication" above.
- **JWT over sessions** — stateless, no server-side session store needed for this API's scope;
  tradeoff is no server-side revocation before expiry (see Assumptions).
- **404-not-403 for unauthorized resource access** — see "Authorization" above.
- **UUID primary keys** — sequential integer IDs would let a caller guess adjacent project/task
  IDs; UUIDs don't prevent unauthorized *access* (the ownership check does that) but they do
  prevent trivial ID enumeration as a reconnaissance step.
- **No password ever leaves `core/security.py`'s hashing functions** — not logged, not in any
  Pydantic response schema, not in the OpenAPI schema (verified: `password_hash` does not appear
  anywhere in `/openapi.json`).

## Assumptions and tradeoffs

Phase 1:

- No business models were needed yet to validate the database/migration infrastructure, so
  Phase 1's initial Alembic migration was intentionally empty.
- `psycopg` (v3, binary) was chosen over `psycopg2` as the actively-developed driver with
  first-class SQLAlchemy 2.x support and no separate system build dependencies.

Phase 2:

- **JWTs are not revocable before expiry.** There's no blocklist/refresh-token rotation — logout
  is client-side only (discard the token). Access tokens default to 60 minutes
  (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`); a real deployment would likely add short-lived access
  tokens plus refresh tokens, or a revocation list in Redis. Deferred as out of scope for this
  phase's authentication requirements.
- **`Notification.task_id` is non-nullable.** Both notification types implemented so far
  (`task_overdue`, `task_reassigned`) are inherently about a specific task. If a future
  notification type doesn't relate to a task, this column would need to become nullable — not
  anticipated speculatively here.
- **No project-level collaborators.** The assignment describes project *ownership*
  ("a user should not be able to view or edit another user's project"), not shared/multi-user
  projects, so `Project` has a single `owner_id` and no membership table. Revisit if the real
  requirement turns out to include shared projects.
- **No composite indexes yet** on `tasks` (e.g. `(project_id, status)`) — see "Indexing
  decisions" above; better chosen once the Task-filtering endpoint's real query shape exists.
- This machine's local environment has other services already bound to ports 5432, 6379, and 8000
  (a native PostgreSQL install, another Docker Compose project). `docker-compose.yml`'s host-side
  ports are therefore overridable via `API_HOST_PORT`/`POSTGRES_HOST_PORT`/`REDIS_HOST_PORT` (see
  "Environment variables"); the documented defaults still match the assignment's expected
  `localhost:8000` etc., and container-to-container networking is untouched.

## What's next (Phase 3+)

Task CRUD with search/filtering/pagination (the indexes above are already in place for it),
Redis-backed `/tasks` caching with invalidation on write, Celery-based notification generation
(overdue tasks, reassignment) as background jobs, `/metrics`, CI pipeline, and deployment.
