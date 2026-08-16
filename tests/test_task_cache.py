import uuid

import redis as redis_lib
from fastapi.testclient import TestClient

import app.cache.redis as redis_cache
from app.cache.keys import build_task_list_cache_key
from app.core.config import get_settings
from app.models.task import TaskStatus
from app.schemas.task import TaskFilters
from app.services import task_service
from tests.conftest import auth_headers, create_project, create_task


class _BrokenRedis:
    """A redis.Redis stand-in where every operation raises, simulating an
    unreachable/down Redis without needing a real broken connection (which
    would be slow and OS-dependent to set up deterministically in tests)."""

    def _fail(self, *_args: object, **_kwargs: object) -> None:
        raise redis_lib.ConnectionError("simulated redis outage")

    get = set = sadd = smembers = delete = expire = _fail

    def close(self) -> None:
        pass


def _current_user_id(client: TestClient, headers: dict) -> uuid.UUID:
    return uuid.UUID(client.get("/auth/me", headers=headers).json()["id"])


class TestCacheKeyBuilder:
    """Pure unit tests -- no DB/Redis needed."""

    def test_different_status_produces_different_keys(self) -> None:
        user_id = uuid.uuid4()
        key_todo = build_task_list_cache_key(user_id, TaskFilters(status=TaskStatus.TODO))
        key_done = build_task_list_cache_key(user_id, TaskFilters(status=TaskStatus.DONE))

        assert key_todo != key_done

    def test_different_pages_produce_different_keys(self) -> None:
        user_id = uuid.uuid4()
        key_1 = build_task_list_cache_key(user_id, TaskFilters(page=1))
        key_2 = build_task_list_cache_key(user_id, TaskFilters(page=2))

        assert key_1 != key_2

    def test_different_users_produce_different_keys(self) -> None:
        filters = TaskFilters()
        key_a = build_task_list_cache_key(uuid.uuid4(), filters)
        key_b = build_task_list_cache_key(uuid.uuid4(), filters)

        assert key_a != key_b

    def test_identical_inputs_produce_identical_keys(self) -> None:
        user_id = uuid.uuid4()
        filters = TaskFilters(status=TaskStatus.IN_PROGRESS, page=2, page_size=10)

        assert build_task_list_cache_key(user_id, filters) == build_task_list_cache_key(
            user_id, filters
        )


def test_cache_miss_creates_cache_entry(client: TestClient, redis_client: redis_lib.Redis) -> None:
    headers = auth_headers(client, "miss1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Only task")
    user_id = _current_user_id(client, headers)

    response = client.get("/tasks", headers=headers)

    assert response.status_code == 200
    assert [t["title"] for t in response.json()["items"]] == ["Only task"]
    key = build_task_list_cache_key(user_id, TaskFilters())
    assert redis_client.get(key) is not None


def test_cache_hit_skips_database_query(
    client: TestClient, monkeypatch: object
) -> None:
    headers = auth_headers(client, "hit1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Cached task")

    call_count = 0
    original_list_tasks = task_service.list_tasks

    def counting_list_tasks(*args: object, **kwargs: object):
        nonlocal call_count
        call_count += 1
        return original_list_tasks(*args, **kwargs)

    monkeypatch.setattr(task_service, "list_tasks", counting_list_tasks)

    first = client.get("/tasks", headers=headers)
    second = client.get("/tasks", headers=headers)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert call_count == 1, "second request should have been served from cache, not the DB"


def test_user_isolation_cache_cannot_leak_between_users(client: TestClient) -> None:
    headers_a = auth_headers(client, "isoA@example.com")
    headers_b = auth_headers(client, "isoB@example.com")
    project_a = create_project(client, headers_a)
    project_b = create_project(client, headers_b)
    create_task(client, headers_a, project_a, title="A's task")
    create_task(client, headers_b, project_b, title="B's task")

    # Identical (empty) filters for both -- if the cache key didn't include
    # user identity, B could receive A's cached response here.
    response_a = client.get("/tasks", headers=headers_a)
    response_b = client.get("/tasks", headers=headers_b)

    titles_a = {t["title"] for t in response_a.json()["items"]}
    titles_b = {t["title"] for t in response_b.json()["items"]}
    assert titles_a == {"A's task"}
    assert titles_b == {"B's task"}


def test_task_creation_invalidates_cache(client: TestClient) -> None:
    headers = auth_headers(client, "createinv@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="First")

    client.get("/tasks", headers=headers)  # populate cache
    create_task(client, headers, project_id, title="Second")
    response = client.get("/tasks", headers=headers)

    titles = {t["title"] for t in response.json()["items"]}
    assert titles == {"First", "Second"}


def test_task_status_update_invalidates_cache(client: TestClient) -> None:
    """Directly tests the assignment's stale-read requirement: a status
    change must not leave a task visible under its old status filter or
    missing from its new one."""
    headers = auth_headers(client, "statusinv@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id, title="Flip me", status="todo")

    client.get("/tasks", params={"status": "todo"}, headers=headers)  # populate

    client.patch(f"/tasks/{task['id']}", json={"status": "done"}, headers=headers)

    todo_after = client.get("/tasks", params={"status": "todo"}, headers=headers).json()
    done_after = client.get("/tasks", params={"status": "done"}, headers=headers).json()
    assert task["id"] not in {t["id"] for t in todo_after["items"]}
    assert task["id"] in {t["id"] for t in done_after["items"]}


def test_assignee_update_invalidates_cache(client: TestClient) -> None:
    """Only the project owner can ever see a task via GET /tasks (assignees
    who aren't the owner have no cache entry at all -- see README
    "Authorization"), so this is framed around the owner's own
    assignee-filtered views before and after reassignment."""
    owner_headers = auth_headers(client, "assigninv_owner@example.com")
    old_assignee_headers = auth_headers(client, "assigninv_old@example.com")
    new_assignee_headers = auth_headers(client, "assigninv_new@example.com")
    old_assignee_id = str(_current_user_id(client, old_assignee_headers))
    new_assignee_id = str(_current_user_id(client, new_assignee_headers))
    project_id = create_project(client, owner_headers)
    task = create_task(
        client, owner_headers, project_id, title="Reassign me", assignee_id=old_assignee_id
    )

    client.get("/tasks", params={"assignee_id": old_assignee_id}, headers=owner_headers)
    client.get("/tasks", params={"assignee_id": new_assignee_id}, headers=owner_headers)

    client.patch(
        f"/tasks/{task['id']}", json={"assignee_id": new_assignee_id}, headers=owner_headers
    )

    old_after = client.get(
        "/tasks", params={"assignee_id": old_assignee_id}, headers=owner_headers
    ).json()
    new_after = client.get(
        "/tasks", params={"assignee_id": new_assignee_id}, headers=owner_headers
    ).json()
    assert task["id"] not in {t["id"] for t in old_after["items"]}
    assert task["id"] in {t["id"] for t in new_after["items"]}


def test_due_date_update_invalidates_cache(client: TestClient) -> None:
    headers = auth_headers(client, "dateinv@example.com")
    project_id = create_project(client, headers)
    task = create_task(
        client, headers, project_id, title="Move me", due_date="2026-08-01T00:00:00Z"
    )
    early_range = {"due_date_from": "2026-07-25T00:00:00Z", "due_date_to": "2026-08-05T00:00:00Z"}
    late_range = {"due_date_from": "2026-09-01T00:00:00Z", "due_date_to": "2026-09-10T00:00:00Z"}

    client.get("/tasks", params=early_range, headers=headers)  # populate
    client.get("/tasks", params=late_range, headers=headers)  # populate

    client.patch(
        f"/tasks/{task['id']}", json={"due_date": "2026-09-05T00:00:00Z"}, headers=headers
    )

    early_after = client.get("/tasks", params=early_range, headers=headers).json()
    late_after = client.get("/tasks", params=late_range, headers=headers).json()
    assert task["id"] not in {t["id"] for t in early_after["items"]}
    assert task["id"] in {t["id"] for t in late_after["items"]}


def test_delete_invalidates_cache(client: TestClient) -> None:
    headers = auth_headers(client, "deleteinv@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id, title="Doomed")

    client.get("/tasks", headers=headers)  # populate

    client.delete(f"/tasks/{task['id']}", headers=headers)
    response = client.get("/tasks", headers=headers)

    assert task["id"] not in {t["id"] for t in response.json()["items"]}


def test_get_tasks_falls_back_to_database_when_redis_is_down(
    client: TestClient, monkeypatch: object
) -> None:
    headers = auth_headers(client, "redisdown1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Still here")

    monkeypatch.setattr(redis_cache, "redis_client", _BrokenRedis())

    response = client.get("/tasks", headers=headers)

    assert response.status_code == 200
    assert [t["title"] for t in response.json()["items"]] == ["Still here"]


def test_mutations_succeed_when_redis_is_down(
    client: TestClient, monkeypatch: object
) -> None:
    headers = auth_headers(client, "redisdown2@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id, title="Original")

    monkeypatch.setattr(redis_cache, "redis_client", _BrokenRedis())

    create_response = client.post(
        f"/projects/{project_id}/tasks", json={"title": "New despite outage"}, headers=headers
    )
    update_response = client.patch(
        f"/tasks/{task['id']}", json={"status": "done"}, headers=headers
    )
    delete_response = client.delete(f"/tasks/{task['id']}", headers=headers)

    assert create_response.status_code == 201
    assert update_response.status_code == 200
    assert delete_response.status_code == 204


def test_cached_entry_has_a_finite_ttl(client: TestClient, redis_client: redis_lib.Redis) -> None:
    headers = auth_headers(client, "ttl1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id)
    user_id = _current_user_id(client, headers)

    client.get("/tasks", headers=headers)

    key = build_task_list_cache_key(user_id, TaskFilters())
    ttl = redis_client.ttl(key)
    configured_ttl = get_settings().task_list_cache_ttl_seconds
    assert 0 < ttl <= configured_ttl
