from fastapi.testclient import TestClient

from tests.conftest import auth_headers, create_project, create_task


def test_owner_can_create_task(client: TestClient) -> None:
    headers = auth_headers(client, "owner@example.com")
    project_id = create_project(client, headers)

    response = client.post(
        f"/projects/{project_id}/tasks",
        json={
            "title": "Prepare research report",
            "description": "Complete the final report",
            "status": "todo",
            "due_date": "2026-08-25T18:00:00Z",
        },
        headers=headers,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Prepare research report"
    assert body["status"] == "todo"
    assert body["project_id"] == project_id
    assert body["due_date"] == "2026-08-25T18:00:00Z"


def test_create_task_requires_authentication(client: TestClient) -> None:
    headers = auth_headers(client, "owner2@example.com")
    project_id = create_project(client, headers)

    response = client.post(f"/projects/{project_id}/tasks", json={"title": "T"})

    assert response.status_code in (401, 403)


def test_non_owner_cannot_create_task(client: TestClient) -> None:
    headers_a = auth_headers(client, "a1@example.com")
    headers_b = auth_headers(client, "b1@example.com")
    project_id = create_project(client, headers_a)

    response = client.post(
        f"/projects/{project_id}/tasks", json={"title": "Hijack"}, headers=headers_b
    )

    assert response.status_code == 404


def test_create_task_in_nonexistent_project_fails(client: TestClient) -> None:
    headers = auth_headers(client, "owner3@example.com")

    response = client.post(
        "/projects/00000000-0000-0000-0000-000000000000/tasks",
        json={"title": "T"},
        headers=headers,
    )

    assert response.status_code == 404


def test_create_task_with_invalid_assignee_fails(client: TestClient) -> None:
    headers = auth_headers(client, "owner4@example.com")
    project_id = create_project(client, headers)

    response = client.post(
        f"/projects/{project_id}/tasks",
        json={"title": "T", "assignee_id": "00000000-0000-0000-0000-000000000000"},
        headers=headers,
    )

    assert response.status_code == 422


def test_create_task_with_valid_assignee_works(client: TestClient) -> None:
    headers = auth_headers(client, "owner5@example.com")
    assignee_headers = auth_headers(client, "assignee5@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)

    response = client.post(
        f"/projects/{project_id}/tasks",
        json={"title": "T", "assignee_id": assignee_id},
        headers=headers,
    )

    assert response.status_code == 201
    assert response.json()["assignee_id"] == assignee_id


def test_create_task_with_invalid_status_fails(client: TestClient) -> None:
    headers = auth_headers(client, "owner6@example.com")
    project_id = create_project(client, headers)

    response = client.post(
        f"/projects/{project_id}/tasks",
        json={"title": "T", "status": "not_a_status"},
        headers=headers,
    )

    assert response.status_code == 422


def test_create_task_with_naive_due_date_fails(client: TestClient) -> None:
    headers = auth_headers(client, "owner7@example.com")
    project_id = create_project(client, headers)

    response = client.post(
        f"/projects/{project_id}/tasks",
        json={"title": "T", "due_date": "2026-08-25T18:00:00"},
        headers=headers,
    )

    assert response.status_code == 422


def test_owner_can_retrieve_task(client: TestClient) -> None:
    headers = auth_headers(client, "owner8@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id, title="Mine")

    response = client.get(f"/tasks/{task['id']}", headers=headers)

    assert response.status_code == 200
    assert response.json()["title"] == "Mine"


def test_non_owner_cannot_retrieve_task(client: TestClient) -> None:
    headers_a = auth_headers(client, "a2@example.com")
    headers_b = auth_headers(client, "b2@example.com")
    project_id = create_project(client, headers_a)
    task = create_task(client, headers_a, project_id)

    response = client.get(f"/tasks/{task['id']}", headers=headers_b)

    assert response.status_code == 404


def test_being_assignee_does_not_grant_task_access(client: TestClient) -> None:
    """Explicit assumption for this phase: assignment does not imply project
    ownership. Only the project owner has task management authority, so the
    assignee of a task they don't own must still be denied direct access."""
    owner_headers = auth_headers(client, "assignee_owner@example.com")
    assignee_headers = auth_headers(client, "assignee_only@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, owner_headers)
    task = create_task(client, owner_headers, project_id, assignee_id=assignee_id)

    get_response = client.get(f"/tasks/{task['id']}", headers=assignee_headers)
    list_response = client.get("/tasks", headers=assignee_headers)

    assert get_response.status_code == 404
    assert task["id"] not in {t["id"] for t in list_response.json()["items"]}


def test_retrieve_nonexistent_task_returns_404(client: TestClient) -> None:
    headers = auth_headers(client, "owner9@example.com")

    response = client.get(
        "/tasks/00000000-0000-0000-0000-000000000000", headers=headers
    )

    assert response.status_code == 404


def test_owner_can_update_title(client: TestClient) -> None:
    headers = auth_headers(client, "owner10@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id, title="Old")

    response = client.patch(
        f"/tasks/{task['id']}", json={"title": "New"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["title"] == "New"


def test_owner_can_update_description(client: TestClient) -> None:
    headers = auth_headers(client, "owner11@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    response = client.patch(
        f"/tasks/{task['id']}", json={"description": "Updated desc"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["description"] == "Updated desc"


def test_owner_can_update_status(client: TestClient) -> None:
    headers = auth_headers(client, "owner12@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    response = client.patch(
        f"/tasks/{task['id']}", json={"status": "in_progress"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["status"] == "in_progress"


def test_owner_can_update_assignee(client: TestClient) -> None:
    headers = auth_headers(client, "owner13@example.com")
    assignee_headers = auth_headers(client, "assignee13@example.com")
    assignee_id = client.get("/auth/me", headers=assignee_headers).json()["id"]
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    response = client.patch(
        f"/tasks/{task['id']}", json={"assignee_id": assignee_id}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["assignee_id"] == assignee_id


def test_owner_can_update_due_date(client: TestClient) -> None:
    headers = auth_headers(client, "owner14@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    response = client.patch(
        f"/tasks/{task['id']}",
        json={"due_date": "2026-09-01T00:00:00Z"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["due_date"] == "2026-09-01T00:00:00Z"


def test_partial_update_preserves_omitted_fields(client: TestClient) -> None:
    headers = auth_headers(client, "owner15@example.com")
    project_id = create_project(client, headers)
    task = create_task(
        client, headers, project_id, title="Keep me", description="Keep this too"
    )

    response = client.patch(
        f"/tasks/{task['id']}", json={"status": "done"}, headers=headers
    )

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "Keep me"
    assert body["description"] == "Keep this too"
    assert body["status"] == "done"


def test_update_with_invalid_assignee_fails(client: TestClient) -> None:
    headers = auth_headers(client, "owner16@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    response = client.patch(
        f"/tasks/{task['id']}",
        json={"assignee_id": "00000000-0000-0000-0000-000000000000"},
        headers=headers,
    )

    assert response.status_code == 422


def test_non_owner_cannot_update_task(client: TestClient) -> None:
    headers_a = auth_headers(client, "a3@example.com")
    headers_b = auth_headers(client, "b3@example.com")
    project_id = create_project(client, headers_a)
    task = create_task(client, headers_a, project_id)

    response = client.patch(
        f"/tasks/{task['id']}", json={"title": "Hijacked"}, headers=headers_b
    )

    assert response.status_code == 404


def test_owner_can_delete_task(client: TestClient) -> None:
    headers = auth_headers(client, "owner17@example.com")
    project_id = create_project(client, headers)
    task = create_task(client, headers, project_id)

    delete_response = client.delete(f"/tasks/{task['id']}", headers=headers)
    get_response = client.get(f"/tasks/{task['id']}", headers=headers)

    assert delete_response.status_code == 204
    assert get_response.status_code == 404


def test_non_owner_cannot_delete_task(client: TestClient) -> None:
    headers_a = auth_headers(client, "a4@example.com")
    headers_b = auth_headers(client, "b4@example.com")
    project_id = create_project(client, headers_a)
    task = create_task(client, headers_a, project_id)

    response = client.delete(f"/tasks/{task['id']}", headers=headers_b)
    still_there = client.get(f"/tasks/{task['id']}", headers=headers_a)

    assert response.status_code == 404
    assert still_there.status_code == 200


def test_list_project_tasks_returns_only_that_projects_tasks(client: TestClient) -> None:
    headers = auth_headers(client, "owner18@example.com")
    project_a = create_project(client, headers, "A")
    project_b = create_project(client, headers, "B")
    create_task(client, headers, project_a, title="In A")
    create_task(client, headers, project_b, title="In B")

    response = client.get(f"/projects/{project_a}/tasks", headers=headers)

    assert response.status_code == 200
    titles = [t["title"] for t in response.json()["items"]]
    assert titles == ["In A"]


def test_non_owner_cannot_list_project_tasks(client: TestClient) -> None:
    headers_a = auth_headers(client, "a5@example.com")
    headers_b = auth_headers(client, "b5@example.com")
    project_id = create_project(client, headers_a)
    create_task(client, headers_a, project_id)

    response = client.get(f"/projects/{project_id}/tasks", headers=headers_b)

    assert response.status_code == 404
