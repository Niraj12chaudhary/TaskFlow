# TaskFlow

Task Management API with Notifications — a backend take-home assignment implemented
incrementally, phase by phase. This README reflects **Phase 1 (project foundation)**,
**Phase 2 (domain models, authentication, project CRUD/authorization)**, **Phase 3
(task CRUD, task authorization, filtering, and pagination)**, and **Phase 4
(Redis-backed caching for `GET /tasks`)**.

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
- **Not yet implemented:** Celery notification jobs, `/metrics`, CI pipeline, deployment. See
  "What's next" at the bottom.

## Architecture overview

```
app/
├── main.py              # FastAPI app assembly, router registration
├── api/
│   ├── deps.py            # Shared request dependencies (get_current_user)
│   └── routes/             # HTTP layer — one router module per resource area
│       ├── auth.py           # signup / login / me
│       ├── projects.py       # project CRUD
│       └── tasks.py          # task CRUD, filtering, pagination, cache-aside GET /tasks
├── cache/
│   ├── redis.py            # Shared Redis client + failure-safe GET/SET/SADD/DEL wrappers
│   ├── keys.py              # Deterministic task-list cache key builder
│   └── task_cache.py         # Cache-aside get/set + invalidation for task lists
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

`app/cache/` is a peer of `services/`, not a wrapper around it: `task_service.list_tasks` (the
Postgres query) knows nothing about Redis, and `app/cache/task_cache.py` knows nothing about
SQLAlchemy — the route in `api/routes/tasks.py::list_tasks` is the only place that wires them
together (cache lookup → on miss, call the service → write the result back). See "Caching
architecture" below.

## Technology stack

- **Python 3.11**, **FastAPI** for the HTTP layer.
- **PostgreSQL** via **SQLAlchemy 2.x** (`psycopg` v3 driver) and **Alembic** for migrations.
- **Redis** (`redis` / redis-py) — cache-aside caching for `GET /tasks` as of Phase 4; provisioned
  since Phase 1.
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
| `TASK_LIST_CACHE_TTL_SECONDS` | TTL (seconds) for cached `GET /tasks` responses; default `60` (see "Caching architecture") |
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

Three migrations: Phase 1's empty one, Phase 2's `users`/`projects`/`tasks`/`notifications`
tables, and Phase 3's index change (drops the single-column `ix_tasks_project_id`, adds the
composite `ix_tasks_project_id_created_at` — see "Database schema" above). Each has been verified
against a clean database (fresh volume, `alembic upgrade head` from nothing) and round-tripped
with `alembic downgrade -1` then `alembic upgrade head` again. The Phase 2 migration's downgrade
explicitly drops the two Postgres `ENUM` types it creates (`task_status`, `notification_type`),
since dropping a table does not drop the enum type backing its column and autogenerate doesn't add
that automatically; the Phase 3 migration is a plain index swap with a symmetric downgrade.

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

## What's next (Phase 5+)

Celery-based notification generation (overdue tasks, reassignment) as background jobs, `/metrics`,
CI pipeline, and deployment.
