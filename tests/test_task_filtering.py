from fastapi.testclient import TestClient

from tests.conftest import auth_headers, create_project, create_task


def _get_tasks(client: TestClient, headers: dict, **params) -> dict:
    return client.get("/tasks", params=params, headers=headers).json()


def test_filter_by_status(client: TestClient) -> None:
    headers = auth_headers(client, "status1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Todo task", status="todo")
    create_task(client, headers, project_id, title="Doing task", status="in_progress")
    create_task(client, headers, project_id, title="Done task", status="done")

    response = client.get("/tasks", params={"status": "todo"}, headers=headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert {t["title"] for t in items} == {"Todo task"}
    assert all(t["status"] == "todo" for t in items)


def test_filter_by_assignee(client: TestClient) -> None:
    headers = auth_headers(client, "assign1@example.com")
    assignee_headers = auth_headers(client, "assignee_target@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Assigned", assignee_id=assignee_id)
    create_task(client, headers, project_id, title="Unassigned")

    response = client.get("/tasks", params={"assignee_id": assignee_id}, headers=headers)

    assert response.status_code == 200
    items = response.json()["items"]
    assert {t["title"] for t in items} == {"Assigned"}


def test_filter_by_due_date_range(client: TestClient) -> None:
    headers = auth_headers(client, "duedate1@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Early", due_date="2026-08-01T00:00:00Z")
    create_task(client, headers, project_id, title="Mid", due_date="2026-08-15T00:00:00Z")
    create_task(client, headers, project_id, title="Late", due_date="2026-08-31T00:00:00Z")
    create_task(client, headers, project_id, title="No date")

    response = client.get(
        "/tasks",
        params={
            "due_date_from": "2026-08-10T00:00:00Z",
            "due_date_to": "2026-08-20T00:00:00Z",
        },
        headers=headers,
    )

    assert response.status_code == 200
    titles = {t["title"] for t in response.json()["items"]}
    assert titles == {"Mid"}


def test_due_date_range_is_inclusive(client: TestClient) -> None:
    headers = auth_headers(client, "duedate2@example.com")
    project_id = create_project(client, headers)
    create_task(client, headers, project_id, title="Boundary", due_date="2026-08-10T00:00:00Z")

    response = client.get(
        "/tasks",
        params={
            "due_date_from": "2026-08-10T00:00:00Z",
            "due_date_to": "2026-08-10T00:00:00Z",
        },
        headers=headers,
    )

    assert {t["title"] for t in response.json()["items"]} == {"Boundary"}


def test_due_date_from_after_due_date_to_is_rejected(client: TestClient) -> None:
    headers = auth_headers(client, "duedate3@example.com")

    response = client.get(
        "/tasks",
        params={
            "due_date_from": "2026-08-20T00:00:00Z",
            "due_date_to": "2026-08-10T00:00:00Z",
        },
        headers=headers,
    )

    assert response.status_code == 422


def test_naive_due_date_filter_is_rejected(client: TestClient) -> None:
    headers = auth_headers(client, "duedate4@example.com")

    response = client.get(
        "/tasks", params={"due_date_from": "2026-08-10T00:00:00"}, headers=headers
    )

    assert response.status_code == 422


def test_combined_status_and_assignee_filter(client: TestClient) -> None:
    headers = auth_headers(client, "combo1@example.com")
    assignee_headers = auth_headers(client, "combo1_assignee@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)
    create_task(
        client, headers, project_id, title="Match", status="in_progress", assignee_id=assignee_id
    )
    create_task(
        client, headers, project_id, title="Wrong status", status="todo", assignee_id=assignee_id
    )
    create_task(client, headers, project_id, title="Wrong assignee", status="in_progress")

    response = client.get(
        "/tasks",
        params={"status": "in_progress", "assignee_id": assignee_id},
        headers=headers,
    )

    assert {t["title"] for t in response.json()["items"]} == {"Match"}


def test_combined_status_and_date_range_filter(client: TestClient) -> None:
    headers = auth_headers(client, "combo2@example.com")
    project_id = create_project(client, headers)
    create_task(
        client, headers, project_id, title="Match",
        status="todo", due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong status",
        status="done", due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong date",
        status="todo", due_date="2026-09-15T00:00:00Z",
    )

    response = client.get(
        "/tasks",
        params={
            "status": "todo",
            "due_date_from": "2026-08-01T00:00:00Z",
            "due_date_to": "2026-08-31T00:00:00Z",
        },
        headers=headers,
    )

    assert {t["title"] for t in response.json()["items"]} == {"Match"}


def test_combined_assignee_and_date_range_filter(client: TestClient) -> None:
    headers = auth_headers(client, "combo3@example.com")
    assignee_headers = auth_headers(client, "combo3_assignee@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)
    create_task(
        client, headers, project_id, title="Match",
        assignee_id=assignee_id, due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong assignee",
        due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong date",
        assignee_id=assignee_id, due_date="2026-09-15T00:00:00Z",
    )

    response = client.get(
        "/tasks",
        params={
            "assignee_id": assignee_id,
            "due_date_from": "2026-08-01T00:00:00Z",
            "due_date_to": "2026-08-31T00:00:00Z",
        },
        headers=headers,
    )

    assert {t["title"] for t in response.json()["items"]} == {"Match"}


def test_combined_status_assignee_and_date_range_filter(client: TestClient) -> None:
    headers = auth_headers(client, "combo4@example.com")
    assignee_headers = auth_headers(client, "combo4_assignee@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)
    create_task(
        client, headers, project_id, title="Match",
        status="in_progress", assignee_id=assignee_id, due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong status",
        status="done", assignee_id=assignee_id, due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong assignee",
        status="in_progress", due_date="2026-08-15T00:00:00Z",
    )
    create_task(
        client, headers, project_id, title="Wrong date",
        status="in_progress", assignee_id=assignee_id, due_date="2026-09-15T00:00:00Z",
    )

    response = client.get(
        "/tasks",
        params={
            "status": "in_progress",
            "assignee_id": assignee_id,
            "due_date_from": "2026-08-01T00:00:00Z",
            "due_date_to": "2026-08-31T00:00:00Z",
        },
        headers=headers,
    )

    assert {t["title"] for t in response.json()["items"]} == {"Match"}


class TestGetTasksAuthorization:
    """User A must never see User B's tasks via the global /tasks listing,
    with or without filters supplied."""

    def _setup_two_users(self, client: TestClient):
        headers_a = auth_headers(client, "globalA@example.com")
        headers_b = auth_headers(client, "globalB@example.com")
        project_a = create_project(client, headers_a, "Project A")
        project_b = create_project(client, headers_b, "Project B")
        task_a = create_task(
            client, headers_a, project_a, title="Task A",
            status="todo", due_date="2026-08-15T00:00:00Z",
        )
        task_b = create_task(
            client, headers_b, project_b, title="Task B",
            status="todo", due_date="2026-08-15T00:00:00Z",
        )
        return headers_a, headers_b, task_a, task_b

    def test_unfiltered_listing_excludes_other_users_tasks(self, client: TestClient) -> None:
        headers_a, _, task_a, task_b = self._setup_two_users(client)

        items = _get_tasks(client, headers_a)["items"]

        ids = {t["id"] for t in items}
        assert task_a["id"] in ids
        assert task_b["id"] not in ids

    def test_status_filter_does_not_leak_other_users_tasks(self, client: TestClient) -> None:
        headers_a, _, task_a, task_b = self._setup_two_users(client)

        items = _get_tasks(client, headers_a, status="todo")["items"]

        ids = {t["id"] for t in items}
        assert task_a["id"] in ids
        assert task_b["id"] not in ids

    def test_assignee_filter_does_not_leak_other_users_tasks(self, client: TestClient) -> None:
        headers_a, headers_b, task_a, task_b = self._setup_two_users(client)
        # Give both tasks the same assignee so a naive query could conflate them.
        assignee_headers = auth_headers(client, "shared_assignee@example.com")
        assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
        client.patch(
            f"/tasks/{task_a['id']}", json={"assignee_id": assignee_id}, headers=headers_a
        )
        client.patch(
            f"/tasks/{task_b['id']}", json={"assignee_id": assignee_id}, headers=headers_b
        )

        items = _get_tasks(client, headers_a, assignee_id=assignee_id)["items"]

        ids = {t["id"] for t in items}
        assert task_a["id"] in ids
        assert task_b["id"] not in ids

    def test_date_range_filter_does_not_leak_other_users_tasks(self, client: TestClient) -> None:
        headers_a, _, task_a, task_b = self._setup_two_users(client)

        items = _get_tasks(
            client,
            headers_a,
            due_date_from="2026-08-01T00:00:00Z",
            due_date_to="2026-08-31T00:00:00Z",
        )["items"]

        ids = {t["id"] for t in items}
        assert task_a["id"] in ids
        assert task_b["id"] not in ids
