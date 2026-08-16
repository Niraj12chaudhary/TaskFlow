# TaskFlow

Task Management API with Notifications — a backend take-home assignment implemented
incrementally, phase by phase. This README reflects **Phase 1 (project foundation)**,
**Phase 2 (domain models, authentication, project CRUD/authorization)**, **Phase 3
(task CRUD, task authorization, filtering, and pagination)**, **Phase 4 (Redis-backed
caching for `GET /tasks`)**, **Phase 5 (Celery background jobs: reassignment and
overdue-task notifications)**, and **Phase 6 (metrics, CI, deployment)** — the complete
system as specified by the assignment.

## Phase status

- **Phase 1 — done.** Project foundation: layered structure, config, DB/session scaffolding,
  Alembic, Docker Compose, `GET /`, `GET /health`.
- **Phase 2 — done.** `User`/`Project`/`Task`/`Notification` models and relationships, JWT
  authentication (signup/login/current-user), full Project CRUD, and per-owner authorization.
- **Phase 3 — done.** Full Task CRUD, task authorization (reusing Phase 2's ownership model),
  `GET /tasks` filtering (status, assignee, due-date range, composable) with pagination and
  deterministic ordering.
- **Phase 4 — done.** Cache-aside Redis caching for `GET /tasks` only: user-scoped, deterministic
  cache keys, finite TTL, explicit invalidation on every task mutation, and graceful fallback to
  PostgreSQL if Redis is unavailable.
- **Phase 5 — done.** Celery worker + Beat scheduler for background notification generation:
  task-reassignment notifications queued from the API, overdue-task notifications on a schedule.
  Database-enforced idempotency (a UNIQUE constraint, not an application-level check) so retries,
  worker restarts, and repeated scheduler runs can never create duplicates.
- **Phase 6 — done.** Prometheus-format `/metrics`, a GitHub Actions CI workflow (lint + migration
  check + full test suite against real Postgres/Redis service containers), a non-root production
  Dockerfile, and a documented/scripted deployment path (no live URL — see "Deployment").
- **Not yet implemented:** nothing required by the assignment. See "What's next" at the bottom for
  what a final review pass would still look at.

## Architecture overview

```
app/
├── main.py              # FastAPI app assembly, router registration
├── api/
│   ├── deps.py            # Shared request dependencies (get_current_user)
│   └── routes/             # HTTP layer — one router module per resource area
│       ├── auth.py           # signup / login / me
│       ├── projects.py       # project CRUD
│       ├── tasks.py          # task CRUD, filtering, pagination, cache-aside GET /tasks
│       ├── health.py         # GET /health (liveness + DB/Redis component checks)
│       └── metrics.py        # GET /metrics (Prometheus exposition format)
├── cache/
│   ├── redis.py            # Shared Redis client + failure-safe GET/SET/SADD/DEL wrappers
│   ├── keys.py              # Deterministic task-list cache key builder
│   └── task_cache.py         # Cache-aside get/set + invalidation for task lists
├── core/
│   ├── config.py          # Pydantic Settings
│   ├── logging.py
│   ├── security.py        # password hashing, JWT issue/verify
│   └── metrics.py         # Prometheus metric definitions + request-instrumentation middleware
├── db/                   # Engine, session factory, declarative base, session_scope() for Celery
├── models/                # SQLAlchemy ORM models (User, Project, Task, Notification)
├── schemas/                # Pydantic request/response schemas
├── services/                # Business logic, kept out of route handlers/Celery tasks
└── workers/
    ├── celery_app.py          # Celery app instance, broker config, Beat schedule
    └── tasks.py                 # Thin Celery task entrypoints (call services/notification_service.py)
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

`app/cache/` is a peer of `services/`, not a wrapper around it: `task_service.list_tasks` (the
Postgres query) knows nothing about Redis, and `app/cache/task_cache.py` knows nothing about
SQLAlchemy — the route in `api/routes/tasks.py::list_tasks` is the only place that wires them
together (cache lookup → on miss, call the service → write the result back). See "Caching
architecture" below.

## Technology stack

- **Python 3.11**, **FastAPI** for the HTTP layer.
- **PostgreSQL** via **SQLAlchemy 2.x** (`psycopg` v3 driver) and **Alembic** for migrations.
- **Redis** (`redis` / redis-py) — cache-aside caching for `GET /tasks` as of Phase 4; also the
  Celery broker (Phase 5); provisioned since Phase 1.
- **Celery** + **Celery Beat** for background jobs (reassignment/overdue notifications), as of
  Phase 5.
- **prometheus-client** for `/metrics`, as of Phase 6.
- **Pydantic Settings** for configuration; **email-validator** for `EmailStr` validation.
- **Argon2** (`argon2-cffi`) for password hashing, **PyJWT** for access tokens.
- **Pytest** + **httpx** (via `fastapi.testclient`) for tests, **Ruff** for lint.
- **Docker** / **Docker Compose** for local infrastructure; **GitHub Actions** for CI (Phase 6).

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

To also process background notification jobs, run the worker and (optionally) the scheduler in
separate terminals — commands actually run and verified during development:

```bash
celery -A app.workers.celery_app worker --loglevel=INFO
celery -A app.workers.celery_app beat --loglevel=INFO
```

`worker` alone is enough to process reassignment notifications (queued by the API); `beat` is
additionally needed for the scheduled overdue scan.

## Docker setup

Brings up the full stack together: API, PostgreSQL, Redis, the Celery worker, and Celery Beat.

```bash
cp .env.example .env
docker compose up --build
```

- API: http://localhost:8000
- Docs: http://localhost:8000/docs

Inside the Compose network, every service reaches PostgreSQL and Redis via the service names
`postgres` and `redis` (never `localhost`) — see `docker-compose.yml`'s `DATABASE_URL`/
`REDIS_URL`/`CELERY_BROKER_URL` overrides, identical across `api`, `celery-worker`, and
`celery-beat` (same image, same env, different `command:`). `celery-worker` and `celery-beat`
have no exposed ports — they aren't HTTP servers.

All three (`api`, `celery-worker`, `celery-beat`) run as a non-root user (`appuser`, created in the
`Dockerfile`) — none of them need to write to the filesystem or need root privileges to bind port
8000 (a normal, non-privileged port), so there's no reason for the container process to run as
root. Verified: `docker exec taskflow-api-1 whoami` → `appuser`.

## Environment variables

See `.env.example` for the full list with placeholder values. Highlights:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `production` etc. |
| `DATABASE_URL` | SQLAlchemy connection string (psycopg v3 driver) |
| `REDIS_URL` | Redis connection string |
| `TASK_LIST_CACHE_TTL_SECONDS` | TTL (seconds) for cached `GET /tasks` responses; default `60` (see "Caching architecture") |
| `CELERY_BROKER_URL` | Redis broker for Celery; same server as `REDIS_URL`, logical DB 1 instead of 0 (see "Background jobs") |
| `CELERY_OVERDUE_SCAN_INTERVAL_SECONDS` | How often celery-beat runs the overdue scan; default `60` |
| `JWT_SECRET_KEY` / `JWT_ALGORITHM` / `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | JWT signing config used by `core/security.py` |
| `API_HOST_PORT` / `POSTGRES_HOST_PORT` / `REDIS_HOST_PORT` | Host-side port overrides for `docker compose` (default 8000/5432/6379); container-to-container traffic always uses the service names/internal ports and is unaffected |

No real secrets are committed; `.env` is gitignored and `.env.example` only holds placeholders.

## Deployment

**No live deployed URL.** The assignment offers a choice — a live URL, or a documented/scripted
deployment path — and this took the documented path: no cloud provider account/credentials were
available in this environment to actually deploy to. What's provided instead: `deploy.sh` (a
deployment script) plus the instructions below, and everything in them has been validated *locally*
against the real Docker images — see "What was and wasn't validated" at the end of this section.

### Chosen approach: a single Docker-capable VM

The assignment explicitly allows "a VM" as a deployment target, and this repository already has a
complete, tested, provider-agnostic deployment specification: `docker-compose.yml`. Rather than
building a second, parallel deployment mechanism (a Kubernetes manifest, a provider-specific
blueprint, etc.) for a take-home whose Docker Compose setup already runs the entire required
architecture correctly, the simplest production-appropriate option is to run *that same
`docker-compose.yml`* on one VM with Docker installed — any provider works (a DigitalOcean droplet,
an EC2 instance, a Fly.io VM, a Hetzner box, ...); none of the deployment steps are provider-specific.

```
                 Internet
                    │
                    ▼
              (reverse proxy / TLS termination --
               provider load balancer or Caddy/nginx;
               not included, see "Not covered" below)
                    │
                    ▼
              api (port 8000)
                    │
        ┌───────────┼───────────┐
        │           │           │
        ▼           ▼           ▼
   PostgreSQL     Redis     celery-worker
   (internal)   (internal)       │
                                  ▼
                            celery-beat
                          (schedules jobs;
                        celery-worker runs them)
```

Every arrow in this diagram is already how `docker-compose.yml` wires the five services together
— nothing new to build, just where to run it.

### Steps

```bash
# On the target VM:
git clone <this-repository> && cd taskflow
cp .env.example .env
# Edit .env: set real values for JWT_SECRET_KEY, POSTGRES_PASSWORD, etc. --
# see "Environment variables" above and "Production configuration" below.
./deploy.sh
```

`deploy.sh`:

1. Refuses to run without a `.env` file present (so a deploy can't silently proceed with the
   placeholder values from `.env.example`).
2. `docker compose up -d --build` — builds and starts all five services. `api`, `celery-worker`,
   and `celery-beat` each declare `depends_on: postgres/redis` with `condition: service_healthy`
   in `docker-compose.yml`, so this step itself already blocks until Postgres and Redis pass their
   healthchecks before anything that needs them starts — no separate wait loop was needed for that.
3. `docker compose exec api alembic upgrade head` — applies migrations.
4. Polls `GET /health` until it responds, then prints the result.

### Environment variables in production

Same variables as local Docker (see "Environment variables" above), populated with real values
instead of the placeholders in `.env.example`:

- `JWT_SECRET_KEY` — must be a long random value, different from the example placeholder. Never
  reuse the local-dev value.
- `POSTGRES_PASSWORD` / database credentials — a real password, not `taskflow`.
- `DATABASE_URL` / `REDIS_URL` / `CELERY_BROKER_URL` — if using the bundled `postgres`/`redis`
  containers (the default), these stay pointed at the `postgres`/`redis` service names exactly as
  in `.env.example`; only the credentials embedded in them change. If instead using an external
  managed Postgres/Redis (see "Alternatives" below), these point at that provider's connection
  strings instead.
- `APP_ENV=production` — informational (read by `Settings.app_env`); nothing in the current code
  branches on it yet, so setting it doesn't change runtime behavior today, but it's there for
  future use (e.g. gating debug-only behavior) and to make the deployment's identity explicit in
  logs/metrics.

No secrets are hardcoded anywhere in the repository; everything above is environment-variable-only,
matching every prior phase's configuration approach.

### Deployment safety

Only the `api` service should be reachable from the public internet. `postgres` and `redis` should
sit on a private/internal network with no public IP or security-group rule permitting inbound
access from outside the VM (or, on a managed-Postgres/Redis alternative, whatever the provider's
"private networking only" option is called). `docker-compose.yml`'s `postgres`/`redis` port
mappings (`POSTGRES_HOST_PORT`/`REDIS_HOST_PORT`) exist for **local development convenience** (so
a developer can `psql`/`redis-cli` into them from their own machine) — in a real deployment on a
VM with a public IP, those published ports should be removed or firewalled, since nothing external
needs to reach Postgres/Redis directly; only the `api`/`celery-worker`/`celery-beat` containers do,
over the internal Compose network, which doesn't require the host ports at all.

### Not covered (explicitly out of scope for this phase)

- **TLS/HTTPS termination.** `uvicorn` here serves plain HTTP on port 8000. A real deployment needs
  a reverse proxy (Caddy, nginx, or the hosting provider's own load balancer/ingress) in front
  handling TLS — not built here, since the specific mechanism is entirely dependent on which VM
  provider/DNS setup is used, and the assignment's own architecture diagram for deployment doesn't
  call for it explicitly.
- **Database backups**, log aggregation/shipping, and horizontal scaling/multiple API replicas
  behind a load balancer. All reasonable next steps for a real production deployment, all beyond
  this assignment's stated scope.
- **Zero-downtime deploys.** `deploy.sh` rebuilds and restarts containers; a brief interruption
  during restart is expected. A real rolling-deploy setup would need multiple API replicas plus a
  load balancer, which circles back to the "horizontal scaling" point above.

### Alternatives considered

Managed PaaS platforms (Render, Railway, Fly.io — all explicitly named as acceptable by the
assignment) could each host this same five-service architecture (a web service for `api`,
background-worker services for `celery-worker`/`celery-beat`, managed Postgres, managed Redis).
They weren't built out as a second, parallel deployment path here: the VM + `docker-compose.yml`
approach above is already complete, already validated locally, and works identically regardless of
*which* VM provider is used — writing a platform-specific blueprint (e.g. a `render.yaml`) for one
particular PaaS would add a second deployment mechanism to document and keep in sync, for a
take-home where "the simplest production-appropriate option," per this phase's own instructions,
is the one already sitting in this repository and proven to work.

### What was and wasn't validated

**Validated, locally, against the real Docker images** (this environment has no external VM or
cloud account available): a full `docker compose up --build` bringing up all five services with
the hardened (non-root) Dockerfile; `alembic upgrade head` against a clean database; `GET /`,
`GET /health` (reporting real Postgres/Redis connectivity), and `GET /metrics` all responding
correctly; a full signup → login → create project → create task → reassign → `GET /tasks` flow,
confirming Redis cache invalidation still works; and the full notification pipeline end-to-end —
watched `celery-beat` fire real scheduled scans and `celery-worker` process them, confirmed exactly
one notification per event even across 5+ repeated scan cycles (live idempotency, not simulated).

**Not validated:** an actual external deployment (no live URL — see the top of this section) and
`deploy.sh` has not been executed against a real remote VM (no such VM was available in this
environment) — its individual commands were, however, each run and verified manually during the
validation above.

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
                 updated_at              SET NULL, indexed)    event_key (unique)
                                       due_date (indexed)      created_at (indexed)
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

**Indexing decisions:** every foreign key is indexed (`owner_id`, `assignee_id`, `user_id`,
`task_id` on notifications). `Task.status`, `Task.assignee_id`, and `Task.due_date` are indexed
individually to support `GET /tasks` filtering by each. `Notification.created_at` is indexed
since a notifications list is almost certainly ordered by recency.

`Task.project_id` is *not* a single-column index — it's the leading column of a composite
`(project_id, created_at)` index instead (added in Phase 3, once the real query shape existed):
`GET /projects/{id}/tasks` filters by `project_id` and orders by `created_at`, so this one index
satisfies both in a single index scan (verified with `EXPLAIN` — see "Task query design" below),
and it still serves any plain `WHERE project_id = ...` lookup via the leftmost-prefix rule, so a
separate single-column index would be redundant. This replaced the Phase 2 single-column
`project_id` index rather than adding alongside it. No further composite indexes were added —
`GET /tasks` (the global listing) necessarily spans multiple projects via a join to
`projects.owner_id`, so no single index on `tasks` can pre-sort that; the per-column filter
indexes plus a normal sort on the (paginated, so small) result are sufficient at this scale.

**Enums enforced at the database level:** `Task.status` (`todo` / `in_progress` / `done`) and
`Notification.type` (`task_overdue` / `task_reassigned`, extensible later via
`ALTER TYPE ... ADD VALUE`) are native Postgres `ENUM` types, not just application-level
validation — an invalid value is rejected by Postgres itself.

**`Notification.event_key`** (`String(255)`, `UNIQUE`, added in Phase 5) is what actually
prevents duplicate notifications under Celery's at-least-once delivery — see "Background jobs" →
"Idempotency strategy" for the full design and why a `UNIQUE` constraint, not an
application-level check, is the only safe mechanism under real concurrency.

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

**Task authorization reuses this exact model rather than inventing a second one.** A task's
authorization is entirely derived from its project's ownership:

- `app/services/task_service.py::get_task_for_owner` is `get_owned_project`'s counterpart for
  tasks — a single query that `JOIN`s `tasks` to `projects` and filters on
  `Project.owner_id == owner_id`, so a task that doesn't exist and a task belonging to a project
  the caller doesn't own are both a `404`, for the same enumeration-prevention reason as projects.
- `list_tasks` (backing both `GET /tasks` and `GET /projects/{id}/tasks`) applies
  `Project.owner_id == owner_id` as an unconditional `WHERE` clause, ANDed in before any of the
  optional status/assignee/due-date filters — so authorization can never be weakened or bypassed
  by which filters happen to be supplied (see "Task query design" below).
- **Explicit assumption, stated by the assignment brief for this phase: being the *assignee* of a
  task does not grant any authorization over it.** Only the project *owner* can create, view,
  update, or delete tasks in that project — an assignee who isn't also the owner gets the same
  `404` as any other non-owner on `GET`/`PATCH`/`DELETE /tasks/{id}`, and their assigned tasks in
  someone else's project never appear in their own `GET /tasks`. Covered explicitly by
  `test_being_assignee_does_not_grant_task_access` in `tests/test_tasks.py`. This mirrors Phase
  2's "no project collaborators" assumption — there's still only one authority per project, its
  owner.

## Task query design

`task_service.list_tasks` is the single query builder behind both `GET /tasks` and
`GET /projects/{id}/tasks` — the project-scoped route just adds one more `AND project_id = :id`
to the same conditions list, so there's exactly one place that knows how to filter/authorize/sort
tasks. The query is built as one SQLAlchemy statement — authorization, filters, ordering, and
pagination (`LIMIT`/`OFFSET`) are all expressed in SQL and executed by Postgres; nothing is
fetched into Python and then filtered, sorted, or paginated in application code. The total count
for pagination metadata is likewise a separate `SELECT count(*)` over the same filtered/joined
subquery, not `len()` on a fetched list.

Verified with `EXPLAIN` against real data that both query shapes use the intended indexes: the
global listing does an index scan on `ix_projects_owner_id` joined (nested loop) against
`ix_tasks_project_id_created_at`; the project-scoped listing does a backward index scan
directly on `ix_tasks_project_id_created_at` for the `project_id` filter and `created_at`
ordering, joined against `ix_projects_owner_id` for the ownership check — in neither case does
Postgres fall back to a sequential scan of `tasks`.

This also happens to be exactly the seam Phase 4 needs: a future cache lookup can wrap
`list_tasks`/the route handler without touching how the query itself is built.

## Task filtering and pagination

`GET /tasks` and `GET /projects/{id}/tasks` share the same query parameters (the latter is
additionally scoped to one project via the URL path, not a query parameter):

| Parameter | Type | Notes |
|---|---|---|
| `status` | `todo` \| `in_progress` \| `done` | exact match |
| `assignee_id` | UUID | exact match |
| `due_date_from` / `due_date_to` | timezone-aware ISO 8601 datetime | inclusive range (`due_date >= from`, `due_date <= to`); `from > to` is rejected with `422` |
| `page` | int, default `1`, minimum `1` | `422` if `< 1` |
| `page_size` | int, default `20`, minimum `1`, **maximum `100`** | `422` if `< 1` or `> 100`; the cap exists so a client can't force an unbounded-size query |

All supplied filters are ANDed together (e.g. `?status=todo&assignee_id=...` returns only tasks
matching both). Filter parsing/validation happens in the `get_task_filters` dependency in
`app/api/routes/tasks.py`, shared by both listing routes.

**Response shape:**

```json
{
  "items": [ /* TaskRead objects */ ],
  "page": 1,
  "page_size": 20,
  "total": 42,
  "pages": 3
}
```

`pages = ceil(total / page_size)` (`0` when `total` is `0`).

**Ordering:** `created_at DESC, id DESC`. `created_at` alone isn't guaranteed unique (two tasks
can be created within the same timestamp), so `id` is added as a stable tiebreaker — without it,
rows sharing a `created_at` could be ordered differently between two pages of the same query,
producing duplicates or gaps. This has no relation to `id` being a UUID (UUIDs aren't
chronological) — it's purely a deterministic tiebreak, not a second sort key with real-world
meaning. Verified by `test_pagination_has_no_duplicates_or_gaps_across_pages`.

## Date/time handling

The API is UTC/timezone-aware end to end:

- `Task.due_date` is stored as `TIMESTAMP WITH TIME ZONE` in Postgres.
- `due_date` on create/update, and `due_date_from`/`due_date_to` on the listing filters, are all
  **required to carry a timezone offset** — a naive datetime (e.g. `"2026-08-25T18:00:00"` with no
  `Z`/offset) is rejected with `422` rather than silently assumed to be UTC or the server's local
  time. Enforced by a Pydantic `field_validator` on `TaskCreate`/`TaskUpdate.due_date`, and by an
  explicit check in `get_task_filters` for the two range parameters (query parameters aren't
  covered by a request-body schema, so this can't be a `field_validator`).
- `due_date_from > due_date_to` is rejected with `422` before any query is built, rather than
  silently executing a range that can never match anything.
- Overdue detection (comparing `due_date` against "now") is explicitly **not** implemented yet —
  that's the background-notification phase's job.

## Caching architecture

`GET /tasks` (the global listing) is cache-backed with Redis, using the cache-aside pattern.
**`GET /projects/{id}/tasks` (the project-scoped listing) is deliberately *not* cached** — the
assignment's cache requirement names `GET /tasks` specifically, and caching a second endpoint
would double the invalidation surface for no required benefit. No other endpoint is cached.

```
GET /tasks
     │
     ▼
Authentication / Authorization (existing, unchanged)
     │
     ▼
Build deterministic cache key  (app/cache/keys.py)
     │
     ▼
   Redis GET
   ╱      ╲
 HIT      MISS
  │          │
  │          ▼
  │   task_service.list_tasks()   (unchanged Phase 3 query — Postgres)
  │          │
  │          ▼
  │       Redis SET (+ add key to this user's index set)
  │          │
  ▼          ▼
   Same TaskListResponse, either way
```

The response is byte-for-byte the same shape regardless of source: both paths return a
`TaskListResponse`, and the cached path deserializes straight back into that same Pydantic model
(`TaskListResponse.model_validate_json(...)`), so the cache is transparent to callers.

### Redis client

`app/cache/redis.py` holds one module-level `redis.Redis` client built from the existing
`REDIS_URL` setting — the same configuration Phase 1 already wired up, not a second mechanism.
redis-py's client is backed by a connection pool and opens sockets lazily per command, returning
them to the pool afterward, so this single shared instance doesn't hold a connection open just by
existing and is safe to reuse across requests (mirrors `app/db/session.py`'s module-level SQLAlchemy
`engine`). Connect/read timeouts are set to 2 seconds so a hung/unreachable Redis degrades quickly
instead of making every request wait.

### Cache key design

```
taskflow:v1:tasks:user:<user_id>:status:<status>:assignee:<assignee_id>:from:<due_date_from>:to:<due_date_to>:page:<page>:size:<page_size>
```

Built by `app/cache/keys.py::build_task_list_cache_key`. Every field that can change the response
is encoded, in a fixed order, so identical inputs always produce an identical key:

- **`v1`** — a version segment. Bumping it after a future response-shape/query-semantics change
  makes every new key an automatic miss against old entries, with nothing to manually clear (old
  entries just age out via TTL).
- **`user:<user_id>`** — the authenticated caller's ID, always present. This is what makes
  cross-user leakage structurally impossible: two different users querying with byte-identical
  filters always get different keys, so a lookup can never return one user's data to another (see
  "User isolation" below).
- **`status` / `assignee` / `from` / `to`** — each optional filter, or the literal string `none`
  when omitted, so "no filter" is itself a distinct, deterministic key segment rather than an
  ambiguous absence.
- **`page` / `size`** — pagination, since each page is a genuinely different response.

`due_date_from`/`due_date_to` are normalized to UTC (`.astimezone(UTC).isoformat()`) before being
placed in the key — two request strings for the same instant (`...Z` vs `...+00:00`) would
otherwise risk producing different key text for what should be the same cache entry. `status` uses
the enum's plain string value, not its Python repr. No part of the key is built with Python's
built-in `hash()` (not stable across processes/restarts) or from unordered/serialized query
params — every segment is written in a fixed position by the function itself.

### User isolation

Guaranteed structurally, not by convention: the cache key format makes it *impossible* to build a
key for one user that collides with another's, because `user:<user_id>` is always the second
segment. There's no code path that could accidentally omit it (it isn't an optional filter — it's
a required parameter of `build_task_list_cache_key`). Verified directly by
`test_user_isolation_cache_cannot_leak_between_users` in `tests/test_task_cache.py`.

### Cached response format

The cached value is `TaskListResponse.model_dump_json()` — the exact same Pydantic schema the API
returns, serialized to JSON — not a pickled SQLAlchemy object and not a bespoke cache-only
structure. Pydantic's JSON mode already handles UUIDs, timezone-aware datetimes, and enum values
correctly, so there's no custom encoder to write or keep in sync with the schema.

### TTL

`TASK_LIST_CACHE_TTL_SECONDS` (default **60**), read from `Settings`, applied by
`app/cache/task_cache.py::set_cached_task_list` — never hardcoded inside the caching logic itself.
Because invalidation (below) is the primary consistency mechanism, TTL functions as a safety net:
it bounds staleness for the rare case invalidation is ever missed (e.g. a DB row changed outside
the API), rather than being relied on as the only thing keeping responses fresh. 60 seconds is a
reasonable default for a task-management tool where a "list my tasks" view doesn't need
sub-second freshness; it's configuration, so it's trivial to tighten or loosen per environment.

### Invalidation strategy

The assignment explicitly treats a stale read after a task update as a bug, so invalidation is
deliberately coarse rather than clever: **every write to `POST/PATCH/DELETE /tasks`(`/projects/
{id}/tasks` for create) invalidates *all* of the affected user's cached `GET /tasks` variants**,
via `app/cache/task_cache.py::invalidate_user_task_cache`. A single task mutation can affect an
unbounded number of cached variants — every status filter, every assignee filter, every date
range, every page — so rather than guess which specific keys are now stale, each write is tracked
in a per-user Redis **set** as it's created:

```
SADD taskflow:v1:tasks:index:user:<user_id> <cache_key>   # on every cache write
```

and invalidation deletes exactly what's tracked, with no `KEYS`/`SCAN` over the keyspace:

```
SMEMBERS taskflow:v1:tasks:index:user:<user_id>   # -> every key ever cached for this user
DEL <those keys>
DEL taskflow:v1:tasks:index:user:<user_id>
```

The index set's own TTL is refreshed to match the cache TTL on every write, so it doesn't
accumulate forever for a user who reads `/tasks` but never triggers a mutation again — it expires
alongside its own contents rather than needing separate cleanup.

**Which user's namespace gets invalidated, and why that's sufficient:** in this data model, only
the *project owner* can ever see a task via `GET /tasks` — an assignee who isn't the owner has no
authorization over the task at all (see "Authorization" above), and therefore never had a cached
view of it to invalidate in the first place. So:

- **Create** (`POST /projects/{id}/tasks`) invalidates the project owner's namespace (the caller,
  since project ownership was already verified to reach this endpoint).
- **Update** (`PATCH /tasks/{id}`, including reassignment) invalidates the project owner's
  namespace. Changing `assignee_id` doesn't require invalidating a *different* user's cache,
  because the previous/new assignee's visibility of the task was never determined by
  `assignee_id` to begin with — only by project ownership, which doesn't change on reassignment.
- **Delete** (`DELETE /tasks/{id}`) invalidates the project owner's namespace.

`test_assignee_update_invalidates_cache` in `tests/test_task_cache.py` verifies the practical
consequence of this directly: after reassignment, the *owner's* `?assignee_id=<old>` view no
longer includes the task and their `?assignee_id=<new>` view does.

### Mutation ordering and Redis failure behavior

PostgreSQL remains the sole source of truth. The route handlers call the DB mutation first and
only invalidate the cache after that commit has already succeeded:

```
PATCH /tasks/{id}  →  Postgres UPDATE + commit  →  (only if that succeeded) invalidate Redis  →  response
```

If the database write fails, invalidation is never attempted — there's nothing to invalidate, and
the (unmodified) cache is still correct. If Redis is unavailable:

- **On `GET /tasks`:** every Redis call is wrapped (`app/cache/redis.py`'s `safe_*` functions)
  to catch `redis.RedisError`, log a `WARNING` (with the key involved, never the request body,
  headers, JWT, or password), and return a miss/no-op rather than raising. A Redis outage
  degrades `GET /tasks` to "always hits Postgres," not to a `500`.
  Verified by `test_get_tasks_falls_back_to_database_when_redis_is_down`.
- **On a mutation:** the same wrappers mean a failed cache write or a failed invalidation is
  logged and swallowed — the mutation's HTTP response still reflects the successful database
  change. The tradeoff is explicit: a mutation that fails to invalidate (because Redis happened to
  be down at that moment) can leave a stale entry alive until its TTL expires, up to 60 seconds by
  default. This is judged an acceptable tradeoff for this assignment's scope — the alternative
  (failing the mutation because the cache couldn't be told about it) would make the cache more
  important than the database it's caching, which is backwards. Verified by
  `test_mutations_succeed_when_redis_is_down`.

### Deliberately not implemented (documented, not silently skipped)

- **No cache-stampede prevention** (distributed locks, request coalescing, etc.). At this
  assignment's scale a thundering-herd on a single cache-miss key isn't a real risk; if it became
  one under much higher concurrency, the standard next step is a short-lived per-key lock (e.g.
  `SET key value NX EX 5`) so only one request repopulates a given key while others either wait
  briefly or read the slightly-stale previous value.
- **No cross-user/global cache-clear endpoint.** Not asked for, and the version prefix already
  gives a manual escape hatch (bump `CACHE_KEY_VERSION`) if the whole cache ever needs to be
  invalidated at once.

### Testing without depending on a developer's local Redis

`tests/conftest.py` points `app.cache.redis.redis_client` at a dedicated Redis **logical DB**
(index 15, well away from the default 0) for the duration of each test, flushing it before and
after — the same isolation principle as the Postgres `<db>_test` database, just using Redis's
built-in DB-index feature instead of a second server. A real Redis must be reachable at
`REDIS_URL` before running `pytest` (`docker compose up -d redis`, or `postgres redis` together).
"Redis unavailable" tests use a small in-test stand-in object whose methods all raise
`redis.ConnectionError`, rather than trying to point at a genuinely unreachable host — that keeps
the failure deterministic and instant instead of depending on OS-specific connection-refused/
timeout behavior.

## Background jobs

Notification generation happens in Celery workers, never synchronously inside an HTTP request.
Two kinds of jobs:

```
Task reassignment (event-driven)          Overdue detection (scheduled)
────────────────────────────────          ──────────────────────────────
PATCH /tasks/{id}                         Celery Beat, every 60s (default)
  DB UPDATE + commit                            │
  │ (only if that succeeded)                    ▼
  ▼                                       scan_overdue_tasks task
queue send_reassignment_notification            │
  │                                              ▼
  ▼                                       SELECT tasks WHERE due_date < now()
Celery broker (Redis, DB 1)                        AND status != 'done'
  │                                              │
  ▼                                              ▼
Celery worker                             for each: create_overdue_notification
  │                                              │
  ▼                                              ▼
notification_service.create_reassignment_    Notification row (or a no-op if one
  notification -> Notification row              already exists for this event)
```

### Why Celery, and why Redis as the broker

Celery is the standard, well-supported choice for background job processing in a Python/FastAPI
stack, and the assignment's own architecture diagram names it directly. Redis is already running
in this stack for caching (Phase 4) — reusing it as the broker means no second piece of
infrastructure to run, deploy, or reason about. It's still one Redis **server**, not a shared
Redis **workload**: the broker uses logical DB 1 (`CELERY_BROKER_URL`), the cache uses DB 0
(`REDIS_URL`), so flushing one can't touch the other, and `docker-compose.yml`'s `redis` service
is the only Redis container either depends on.

No Celery result backend is configured (`result_backend = None`, `task_ignore_result = True`).
These are fire-and-forget processing jobs — nothing in the system ever reads a task's return
value — so paying to store one in Redis would be pure waste.

### Worker architecture

`app/workers/celery_app.py` builds the `Celery` app (broker URL, Beat schedule, the config above)
and nothing else. `app/workers/tasks.py` holds the two `@celery_app.task`-decorated entrypoints,
kept deliberately thin: each opens a session (`app/db/session.py::session_scope()`), delegates the
actual logic to `app/services/notification_service.py`, and handles retry/logging around it. All
of the actual business logic — event-identity construction, the overdue query, the
idempotent-insert pattern — lives in `notification_service.py`, following the same
route-thin/service-does-the-work convention as the rest of the codebase (`task_service.py`,
`project_service.py`).

**Database sessions in Celery tasks are never request-scoped sessions** — there is no request. Each
task creates its own via `session_scope()`, a context manager (not `get_db()`, which is FastAPI's
request-lifecycle-specific dependency) that guarantees rollback-on-exception and always-close,
mirroring `get_db()`'s guarantees without depending on FastAPI at all.

### Task-reassignment notification flow

Detected in the `PATCH /tasks/{id}` route (`app/api/routes/tasks.py::update_task`), not in
`task_service.update_task` itself — the service function stays a plain DB operation with no
knowledge of notifications, exactly like it stayed free of cache-invalidation logic in Phase 4.
The route:

1. Captures `old_assignee_id = task.assignee_id` **before** calling `task_service.update_task`
   (which mutates the same ORM object in place).
2. Calls `task_service.update_task`, which commits the change.
3. Invalidates the task-list cache (unchanged Phase 4 behavior).
4. Compares `updated.assignee_id` (the new value) against `old_assignee_id`. A notification is
   queued **only** when both are true: the value actually changed, and the new value isn't `None`.
   This one comparison is sufficient to correctly reject every case the assignment calls out:
   PATCHing an unrelated field never touches `assignee_id`, so it stays equal to `old_assignee_id`
   (no notification); re-supplying the same assignee is likewise equal (no notification); clearing
   the assignee makes the new value `None` (no notification, no recipient to notify); creating a
   task with an initial assignee never goes through this route at all (no notification).
5. Only after all of the above succeeds does it call
   `app/workers/tasks.py::queue_reassignment_notification`, which mints a fresh `event_id`
   (`uuid.uuid4()`) and calls `.delay()`.

The recipient is always the **new** assignee — never the project owner, never the old assignee.

### Overdue-task notification flow

`celery_app.conf.beat_schedule` runs `scan_overdue_tasks` every
`CELERY_OVERDUE_SCAN_INTERVAL_SECONDS` (default 60). The task calls
`notification_service.find_overdue_tasks`, whose entire filter is one SQL `WHERE` clause —
`due_date < now() AND status != 'done'` — evaluated by Postgres, not a full table scan filtered in
Python; `now()` is `datetime.now(UTC)`, a timezone-aware comparison against `due_date`'s
`TIMESTAMPTZ` column, never a naive local time. For each matching task it calls
`create_overdue_notification`. **Recipient:** the task's assignee if one exists; if the task is
unassigned, the project owner (the only party in this data model who's ever responsible for an
unassigned task) — an explicit design decision, not left unhandled.

Both jobs are safe under **at-least-once** delivery — Celery's actual guarantee, not
exactly-once — and Beat firing an overlapping run before a previous one finishes: see
"Idempotency strategy" below for why repeated/concurrent execution can't produce duplicates.

### Idempotency strategy

`Notification.event_key` (added this phase, `String(255)`, `UNIQUE`) is the actual idempotency
guarantee. `notification_service._create_if_new` does not do a `SELECT` first — it directly
attempts the `INSERT` and catches the resulting `IntegrityError`, because a
"`SELECT`-then-`INSERT`-if-none" pattern is not race-safe: two workers can both pass the `SELECT`
before either has `INSERT`ed. Only a database-level constraint is safe under real concurrency —
verified directly by `test_concurrent_duplicate_notification_prevented_by_db_constraint`, which
races five real threads (each its own connection/transaction, no in-process locking) attempting to
insert the identical `event_key` and asserts exactly one succeeds.

**Event key formats:**

```
reassignment:<task_id>:<new_assignee_id>:<event_id>
overdue:<task_id>:<due_date_iso>
```

- **Reassignment** — `event_id` is a fresh UUID minted once, at the moment the route detects the
  change (step 5 above), then threaded through to the Celery task as an argument. If Celery
  redelivers or retries *that specific job* (broker hiccup, worker crash before ack), the retry
  carries the same `event_id`, so it produces the same `event_key` and the duplicate `INSERT` is
  rejected. A **separate, later** reassignment — even back to the same user — mints its own new
  `event_id` and is correctly free to notify again, because it's a genuinely different event.
- **Overdue** — keyed on the task's `due_date` value itself, not just `task_id`. `due_date` is the
  natural identity of "which overdue event is this": repeated scheduler runs while `due_date` is
  unchanged always compute the same `event_key` (idempotent); if `due_date` changes and the task
  becomes overdue again under the *new* value, that's a different `event_key` and a legitimate new
  notification is created (see `test_due_date_change_to_new_overdue_value_creates_a_new_notification`).
  **Documented limitation:** if `due_date` is later changed back to a value the task was overdue
  under before, that's treated as the same historical event and does not re-notify
  (`test_due_date_reverted_to_a_prior_overdue_value_is_treated_as_the_same_event`) — a deliberately
  simple design (the task's *current* `due_date` is the whole identity) rather than a full
  due-date change-history/version counter, which the assignment's scope doesn't call for.

Two things notifications deliberately never do, both because they represent events that already
happened: completing a task after it already generated an overdue notification does not delete
that notification; and there's no endpoint or job that mass-invalidates/clears notifications.

### Retry and failure handling

Both Celery tasks retry only on `sqlalchemy.exc.OperationalError` (the transient case — a DB
connection blip) — bounded to 3 attempts with a 10-second backoff, logged as a `WARNING` on each
retry attempt so exhaustion is observable in worker logs. Every other outcome is a normal, **non**-
retried result: a task that no longer exists (deleted before the job ran) or a duplicate event both
resolve inside `notification_service` without raising, since they aren't failures. An unexpected
exception of any other type is left to propagate and fail the task outright (visible in Celery's
own logging) rather than being silently retried forever — a real bug shouldn't get infinite,
quiet retries.

**Queueing itself can fail** (broker unreachable) — `queue_reassignment_notification` catches
that broadly and logs a warning rather than raising, because by the time it's called, the task
mutation has already committed successfully; failing the HTTP response at that point would
incorrectly tell the caller their PATCH failed when it didn't. The tradeoff is explicit: if
queueing fails, that one reassignment's notification is simply never generated (there's no outbox
table or later replay mechanism) — considered acceptable for this assignment's scope. A production
system that needed a stronger guarantee here would likely add a transactional outbox (write the
"pending notification" row in the same DB transaction as the task mutation, have a separate
process publish outbox rows to Celery, mark them published) — deliberately not built for this
phase, since the assignment asks to keep scope appropriate and reserve it for "if justified."

### Interaction with Redis caching (Phase 4)

Unrelated concerns, wired together only at the route: `update_task` still invalidates the task-list
cache exactly as it did before this phase, and reassignment-notification queuing is purely an
*additional* step after that, never a replacement for it. Task mutations themselves are still
fully synchronous (`task_service.update_task` runs in the request, as before) — only the
*notification* work moves to Celery, never the mutation.
`test_redis_cache_still_invalidated_after_reassignment_mutation` is a direct regression test for
this.

### Testing without a running worker or broker

Most notification tests call `app/services/notification_service.py` functions directly against the
test's transaction-scoped `db_session` — exactly the "test business behavior independently from the
worker process" the assignment asks for, and the fastest/most precise way to verify idempotency,
recipient selection, and the overdue query's filtering.

A smaller number of tests exercise the real, wired-together path — an HTTP `PATCH` that triggers a
Celery `.delay()` call that runs the actual task function — using Celery's standard **eager** test
mode (`task_always_eager = True`), enabled by the `celery_eager` fixture in `tests/conftest.py`.
The one non-obvious piece: `app/db/session.py::session_scope()` (what every Celery task uses) is
pointed, for the duration of the test, at a session bound to the **same** underlying connection as
`db_session`, wrapped in its own `SAVEPOINT` — the same principle `db_session` already uses for
itself, applied per-call so a Celery task's own `commit()` can't escape the test's outer
transaction. This lets a test drive the real API and assert on what the Celery task actually wrote,
with everything still rolled back cleanly at test end, and without a real broker or worker process.
True end-to-end validation (an actual `celery worker` and `celery beat` process, a real Redis
broker) was run manually against the full Docker Compose stack — see "Running locally" below for
the commands used.

## Metrics and health

### `GET /metrics`

Prometheus exposition format via `prometheus-client` (`app/core/metrics.py`,
`app/api/routes/metrics.py`). `MetricsMiddleware` records every request centrally — no route
handler knows metrics exist:

- **`http_requests_total`** (counter; labels: `method`, `path`, `status`) — total request count,
  broken down by method/route/status.
- **`http_errors_total`** (counter; same labels) — 4xx and 5xx responses only. A dedicated counter
  rather than only relying on filtering `http_requests_total` by status, since the assignment asks
  for error count as its own exposed figure.
- **`http_request_duration_seconds`** (histogram; labels: `method`, `path`) — request latency.

**Label cardinality is deliberately bounded.** `path` is the route's *registered template*
(`request.scope["route"].path`, populated by Starlette's routing during `call_next()`) — e.g.
`/tasks/{task_id}` — never the resolved URL, so the label set stays the size of the route table
regardless of how many distinct tasks/projects/users exist. A request that matches no route at all
(arbitrary or bot traffic) is labeled `"unmatched"` rather than the raw path, for the same reason.
No label is ever a user id, task id, project id, email, or token — any of those would make a label
grow without bound, one new value per distinct id/user ever seen, which is exactly the kind of
unbounded-cardinality metric that makes a Prometheus instance's memory usage climb over time. Also
never logged/exposed as a label: **`/health` and `/metrics` requests themselves are excluded from
these metrics entirely** — they're polled continually by orchestrators/monitoring, not real
application traffic, and counting that polling would mix a near-constant background rate into
"requests by route" (verified by `test_health_and_metrics_endpoints_are_excluded_from_request_metrics`).

Not implemented (out of scope for "basic operational metrics"): per-endpoint SLO/alerting rules,
a Grafana dashboard, trace/span-level instrumentation. `/metrics` is unauthenticated, matching
`/health` — in a real deployment, both would typically be reachable only from a private/internal
network (the scraper), not the public internet; see "Deployment" → "Deployment safety".

### `GET /health`

Extends the check registry Phase 1 scaffolded for exactly this (`app/api/routes/health.py`) with
real database and Redis checks. **Always returns HTTP 200.** This is a deliberate choice: `/health`
is a *liveness* signal ("is the API process itself up and able to respond"), not a *readiness*
gate. If it returned a non-2xx status whenever Postgres or Redis had a transient blip, a deployment
platform's health-based restart policy could conclude the API container itself was dead and restart
it — turning a few seconds of dependency flakiness into an actual API outage, which is a strictly
worse outcome. Dependency health is still fully visible in the JSON body (`components.database`,
`components.redis`, overall `status: "ok"|"degraded"`) for operators, dashboards, or a monitoring
system that specifically wants to alert on `degraded` — it's just not encoded as the HTTP status
code, which is what a naive orchestrator restart-on-failure policy actually keys off of.
`test_health_check_stays_200_when_redis_is_down` verifies this directly.

## API endpoints

| Method | Path | Auth required | Notes |
|---|---|---|---|
| GET | `/` | no | liveness/welcome |
| GET | `/health` | no | liveness + DB/Redis component checks (see "Metrics and health") |
| GET | `/metrics` | no | Prometheus exposition format (see "Metrics and health") |
| POST | `/auth/signup` | no | `409` on duplicate email |
| POST | `/auth/login` | no | `401` on bad credentials |
| GET | `/auth/me` | yes | current user, no password fields |
| POST | `/projects` | yes | create |
| GET | `/projects` | yes | list caller's own projects only |
| GET | `/projects/{id}` | yes | `404` if not found/not owned |
| PATCH | `/projects/{id}` | yes | partial update, `404` if not found/not owned |
| DELETE | `/projects/{id}` | yes | `204`, `404` if not found/not owned |
| POST | `/projects/{id}/tasks` | yes | create; `404` if project not found/not owned; `422` on invalid status/assignee/due_date; invalidates the owner's task-list cache |
| GET | `/projects/{id}/tasks` | yes | list that project's tasks; same filters/pagination as `GET /tasks`; **not** cached (see "Caching architecture") |
| GET | `/tasks` | yes | list caller's tasks across all owned projects; filterable, paginated; **Redis-cached** (cache-aside, see "Caching architecture") |
| GET | `/tasks/{id}` | yes | `404` if not found/not owned (via project) |
| PATCH | `/tasks/{id}` | yes | partial update, `404` if not found/not owned, `422` on invalid assignee; invalidates the owner's task-list cache |
| DELETE | `/tasks/{id}` | yes | `204`, `404` if not found/not owned; invalidates the owner's task-list cache |

Interactive docs (request/response schemas, auth requirement, status codes) are at `/docs`,
generated directly from the FastAPI routes and Pydantic schemas — nothing here is hand-maintained
separately from the code.

## Running migrations

```bash
alembic upgrade head
```

Four migrations: Phase 1's empty one, Phase 2's `users`/`projects`/`tasks`/`notifications` tables,
Phase 3's index change (drops the single-column `ix_tasks_project_id`, adds the composite
`ix_tasks_project_id_created_at` — see "Database schema" above), and Phase 5's
`notifications.event_key` column + `UNIQUE` constraint. Each has been verified against a clean
database (fresh volume, `alembic upgrade head` from nothing) and round-tripped with
`alembic downgrade -1` then `alembic upgrade head` again. The Phase 2 migration's downgrade
explicitly drops the two Postgres `ENUM` types it creates (`task_status`, `notification_type`),
since dropping a table does not drop the enum type backing its column and autogenerate doesn't add
that automatically; Phase 3's is a plain index swap with a symmetric downgrade. Phase 5's
`create_unique_constraint`/`drop_constraint` pair needed an explicit constraint name
(`uq_notifications_event_key`) — autogenerate emitted `None` for both, which builds fine going
forward but makes `downgrade()` fail (`DROP CONSTRAINT` requires an actual name).

## Running tests

```bash
pytest
```

Tests run against a **real PostgreSQL database**, not SQLite or mocks — the assignment
disallows SQLite, and the whole point of testing constraints/cascades is that they only exist in
Postgres. `tests/conftest.py`:

- Derives a `<database>_test` database from `DATABASE_URL` and creates it if missing (a Postgres
  server must be reachable — e.g. `docker compose up -d postgres redis` — before running
  `pytest`; `redis` is needed too as of Phase 4, see below).
- Points the Redis client at a dedicated logical DB (index 15) for each test, flushing it before
  and after, so cache tests are isolated from a developer's local Redis and from each other.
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

Phase 3 adds (`tests/test_tasks.py`, `tests/test_task_filtering.py`, `tests/test_pagination.py`):
task CRUD happy paths and validation (invalid project/assignee/status, naive due dates), the
project-ownership authorization boundary for every task route including the explicit
"assignee-but-not-owner is still denied" case, `GET /tasks` filtering (status, assignee, due-date
range, all pairwise/triple combinations, each ANDed correctly), that filtered/unfiltered
`GET /tasks` never leaks another user's tasks (including when a filter — like a shared
`assignee_id` — could otherwise conflate two users' tasks), and pagination (default/custom
page/page_size, the `page_size` boundary at 100 and rejection above it, invalid `page`/`page_size`,
an empty page past the last one, `total`/`pages` correctness, and a full-scan-across-pages check
that every created task appears exactly once with no duplicates or gaps).

Phase 4 adds (`tests/test_task_cache.py`): cache key determinism (different status/page/user all
produce different keys, identical inputs produce identical keys), a real cache miss followed by a
real cache hit that's verified by monkeypatching `task_service.list_tasks` with a call-counting
wrapper and asserting it only ran once across two identical requests (not just "a Redis key
exists"), cross-user isolation, invalidation on create/status-update/assignee-update/
due-date-update/delete (the status-update case is the assignment's stale-read scenario
verbatim), Redis-outage fallback for both reads and writes, and that a cached entry's TTL is
finite and matches configuration.

Phase 5 adds (`tests/test_notifications.py`, 19 tests): reassignment detection (creates a
notification only on an actual assignee change to a real user; not on an unrelated field update,
a same-assignee PATCH, initial task creation, or clearing the assignee), correct recipient
(new assignee, never the owner or old assignee), reassignment idempotency at the service level
(calling `create_reassignment_notification` twice with the same `event_id` yields one row),
overdue detection (`todo`/`in_progress` + past `due_date` → notified; `done` → ignored; future
`due_date` → ignored), overdue idempotency across repeated scans, multiple overdue tasks each
getting their own notification, a completed task's historical overdue notification surviving
(not deleted), a `due_date` change producing a legitimate second notification versus reverting to
a prior value not re-notifying, the unassigned-task-notifies-owner fallback, one true
Celery-eager-mode integration test of `scan_overdue_tasks` itself, a Redis-cache-invalidation
regression check, and — the concurrency guarantee — five real threads on independent
connections racing to insert the same `event_key`, asserting the database allows exactly one to
succeed (see "Background jobs" → "Idempotency strategy").

Phase 6 adds (`tests/test_metrics.py`, 7 tests; `tests/test_health.py`, +1 test): the metrics
endpoint responds successfully with valid, parseable Prometheus exposition format containing the
expected metric types; request and error counters change by the exact expected delta after real
requests (not merely "a value exists"); a successful response never inflates the error counter;
`/health`/`/metrics` polling doesn't inflate request counts; a real signup's email, password, and
issued JWT never appear anywhere in `/metrics` output; and `/health` stays `200` with
`status: "degraded"` when Redis is simulated as down. All counter assertions check the *change* in
a value across a request, never its absolute value, since the underlying Prometheus registry is
one process-global object shared across the whole test run, not reset per test.

Testing Celery without a running worker/broker uses Celery's **eager** mode plus a
transaction-sharing session factory — see "Background jobs" → "Testing without a running worker
or broker" above for exactly how and why.

## Running linting

```bash
ruff check .
```

`B008` (flagging `Depends(...)` in argument defaults) is disabled project-wide — it's FastAPI's
documented, idiomatic dependency-injection pattern, not the mutable-default-argument bug the rule
exists to catch.

## Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

1. Checkout, set up Python 3.11.
2. `pip install -e ".[dev]"`.
3. `ruff check .` — the job fails if this fails.
4. `alembic upgrade head` against a clean PostgreSQL service container — an **independent**
   validation of the migration chain, since `pytest`'s own schema setup
   (`Base.metadata.create_all`, see "Running tests") doesn't go through Alembic at all and
   wouldn't otherwise catch a broken migration.
5. `pytest` — the same full suite run locally, not a reduced CI-only subset, against PostgreSQL
   and Redis **service containers** with health checks the job waits on (never a database/Redis
   assumed to already be running on some external machine).

None of these steps suppress or ignore failures (no `continue-on-error`, no `|| true`); a failing
lint or test step fails the workflow, which is GitHub Actions' default behavior for a `run:` step
and needed no extra configuration to get right. All credentials used are test-only values scoped
to the job's own ephemeral service containers (e.g. `JWT_SECRET_KEY: ci-test-secret-not-for-
production`) — not production secrets, safe to commit.

**Validated:** every command the workflow runs was executed locally against fresh, disposable
Postgres/Redis containers with *no* `.env` file present and every setting supplied purely through
the same environment variables the workflow sets (mirroring a CI runner exactly) — `pip install`,
`ruff check .`, `alembic upgrade head`, and `pytest` (125 tests) all passed. The workflow YAML was
also parsed to confirm it's syntactically valid. **Not validated:** an actual run on GitHub's
infrastructure — this repository has no configured Git remote in this environment, so the
workflow has never executed on GitHub's own runners. Per the assignment ("It doesn't need a live
green run — the config itself is the deliverable"), this is expected; the config is the
deliverable.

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

Phase 3:

- **Being a task's assignee grants no authorization** — see "Authorization" above. This was an
  explicit instruction for this phase, not an inference; flagged here because it's the kind of
  thing a product decision could later reverse (e.g. "assignees can mark their own tasks done").
- **`assignee_id` accepts any registered user, not just project members** — consistent with
  Phase 2's "no project collaborators" model. There's no concept of project membership to
  restrict against; anyone with an account can be assigned to any task the project owner creates.
- **Invalid `assignee_id` on create/update returns `422`**, not `404` or `400` — treated as a
  semantically-invalid request body (a reference to a resource that doesn't exist), consistent
  with how FastAPI/Pydantic already surface body-validation failures as `422`.
- **No composite index for the global `GET /tasks` listing** — see "Indexing decisions" above;
  it would require denormalizing `owner_id` onto `tasks` (duplicating data the `projects` table
  already owns) for a benefit that doesn't exist at this scale. Revisit if `/tasks` response times
  become a real concern with many projects/tasks per user.
- **Offset-based pagination (`page`/`page_size`), not cursor-based** — simpler to implement and
  reason about, and sufficient for the assignment's stated requirement. Cursor-based pagination
  would scale better for very deep pages but adds complexity (opaque cursor encoding, no more
  "jump to page N") not asked for here.

Phase 4:

- **`GET /projects/{id}/tasks` is not cached**, only `GET /tasks` — see "Caching architecture."
  A required scope decision, not an oversight: caching both would mean two invalidation surfaces
  to keep correct for one requirement that only names the global listing.
- **Invalidation deletes a user's entire task-list cache namespace on every mutation**, rather
  than computing exactly which cached variants a given change affects. Precise invalidation is
  possible in principle (e.g. only invalidate `status=<old>` and `status=<new>` on a status
  change) but requires either parsing/pattern-matching cache keys or maintaining a much richer
  index (which pages/filters currently contain which task IDs) — meaningfully more moving parts
  for a benefit that doesn't matter until cache traffic and per-user cache size are both large.
  Coarse, whole-namespace invalidation is simple, obviously correct (it can't miss a stale
  variant, only ever over-invalidate), and directly satisfies "stale reads are a bug."
- **A failed cache write/invalidation does not fail or retry the mutation.** The database is the
  source of truth; a mutation that "succeeded in Postgres but couldn't tell Redis" still leaves
  the system correct once the stale entry's TTL (default 60s) expires. The alternative — failing
  the HTTP request because the cache couldn't be updated — would make a best-effort cache a hard
  dependency for writes, which is the wrong tradeoff for what a cache is for.
- **No cache-stampede protection** (no distributed lock around cache repopulation) — not needed
  at this scale; documented as a known next step under "Deliberately not implemented" above.
- **TTL default of 60 seconds** is a judgment call for a take-home, not a measured value — real
  usage patterns (how often the same `GET /tasks` query repeats, how tolerable a few seconds of
  staleness is) would inform tuning this in a real deployment. It's configuration
  (`TASK_LIST_CACHE_TTL_SECONDS`) specifically so it can be tuned without a code change.

Phase 5:

- **Overdue-notification recipient falls back to the project owner when a task is unassigned.**
  Not explicitly specified by the assignment; the alternative (silently generating no notification
  for an overdue, unassigned task) seemed like the worse default, since the owner is the only
  party in this data model who's ever accountable for it. Easy to change if a different fallback
  (or none at all) is actually wanted.
- **Reassignment doesn't notify the *old* assignee, and unassigning a task notifies no one.** Both
  explicit instructions/reasonable readings of this phase's scope, not oversights.
- **Overdue-event identity is keyed on the current `due_date` value alone, not a change-history/
  version counter.** Simple and correct for "does this due_date currently represent an event we've
  already notified about," with one accepted limitation: reverting `due_date` to an exact value it
  held before is indistinguishable from the original event and won't re-notify. A full change-log
  (or a monotonically incrementing per-task "due-date version" column) would remove that
  limitation at the cost of real complexity this assignment's scope doesn't call for.
- **No transactional outbox.** A queue-after-commit failure (broker unreachable at the moment a
  reassignment happens) means that one notification is simply never generated — logged, but not
  retried later by any separate mechanism. Explicitly evaluated and deliberately not built (see
  "Background jobs" → "Retry and failure handling"): an outbox is the correct fix if this
  guarantee ever needs to be stronger than "best effort, observable when it fails."
- **No Celery result backend.** These are fire-and-forget jobs; nothing ever reads a task's
  result, so storing one would be pure Redis memory waste.
- **`event_key` uses a fresh UUID for reassignment idempotency, not a deterministic hash of the
  mutation.** A UUID minted once, at detection time, and threaded through to the Celery task is
  simpler to reason about than deriving a stable key from mutation contents, and is sufficient
  because it only needs to be stable across *retries of the same job* (which reuse the same
  argument), not across independent reassignments (which are supposed to be distinguishable).
- **The Celery container processes ran as root**, flagged here as a known gap. **Resolved in
  Phase 6** — see "Docker setup"; all three (`api`/`celery-worker`/`celery-beat`) now run as a
  non-root user.

Phase 6:

- **`/health` always returns HTTP 200, even when a dependency check fails.** A deliberate
  liveness-vs-readiness distinction, not an oversight — see "Metrics and health" for the full
  reasoning (a naive non-2xx-triggers-restart policy would turn a brief Postgres/Redis blip into
  an actual API outage). Dependency status is still visible in the response body.
- **No live deployed URL; the documented/scripted deployment path was chosen instead**, since no
  cloud provider account was available in this environment. `deploy.sh` and the "Deployment"
  section's steps are validated command-by-command locally against the real Docker images, but
  `deploy.sh` itself has not run against a real external VM, and there is no externally-reachable
  URL to check. Explicitly not overstated as "deployed" anywhere in this README.
- **A single VM running `docker-compose.yml`, not a platform-specific blueprint (Render/Railway/
  Fly.io), was the chosen deployment path.** The assignment allows any of these; the VM approach
  reuses infrastructure that already exists and is already validated in this repository, rather
  than introducing and maintaining a second, provider-specific deployment mechanism for a
  take-home. See "Deployment" → "Alternatives considered".
- **TLS termination, backups, log aggregation, and horizontal scaling are explicitly out of
  scope** for the deployment path documented here — see "Deployment" → "Not covered" for why each
  one is a real next step for production but not part of what this phase asks for.
- **`APP_ENV` is read into `Settings` but nothing currently branches on it.** Set to `production`
  in the deployment instructions for identification purposes (logs, future use) even though it
  doesn't change behavior yet — not a broken feature, just not wired to anything yet because
  nothing in the current system needs an environment-conditional code path.
- **CI has not run on GitHub's own infrastructure** — this repository has no configured Git
  remote in this environment. Every command the workflow runs was verified locally instead (see
  "Continuous integration"), consistent with the assignment's explicit allowance that CI "doesn't
  need a live green run."

## What's next

All phases the assignment specifies are implemented. What would still be worth a final review
pass: an end-to-end audit re-reading the original assignment against the actual implementation one
more time looking for gaps; a check of whether any README claim has drifted from the code it
describes; and a look at whether the incremental-commit history as a whole still tells a clean,
readable story. None of these are new features — see "Assumptions and tradeoffs" throughout this
README for the specific, already-identified things a real production system would still want
(TLS termination, backups, horizontal scaling, cache-stampede protection, a transactional outbox
for notification queuing, and the due-date-versioning limitation noted under "Background jobs").
