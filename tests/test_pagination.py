from fastapi.testclient import TestClient

from tests.conftest import auth_headers, create_project, create_task


def _create_n_tasks(client: TestClient, headers: dict, project_id: str, n: int) -> list[str]:
    return [create_task(client, headers, project_id, title=f"Task {i}")["id"] for i in range(n)]


def test_default_pagination(client: TestClient) -> None:
    headers = auth_headers(client, "page1@example.com")
    project_id = create_project(client, headers)
    _create_n_tasks(client, headers, project_id, 25)

    response = client.get("/tasks", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1
    assert body["page_size"] == 20
    assert body["total"] == 25
    assert body["pages"] == 2
    assert len(body["items"]) == 20


def test_custom_page(client: TestClient) -> None:
    headers = auth_headers(client, "page2@example.com")
    project_id = create_project(client, headers)
    _create_n_tasks(client, headers, project_id, 25)

    response = client.get("/tasks", params={"page": 2}, headers=headers)

    body = response.json()
    assert body["page"] == 2
    assert len(body["items"]) == 5


def test_custom_page_size(client: TestClient) -> None:
    headers = auth_headers(client, "page3@example.com")
    project_id = create_project(client, headers)
    _create_n_tasks(client, headers, project_id, 25)

    response = client.get("/tasks", params={"page_size": 10}, headers=headers)

    body = response.json()
    assert body["page_size"] == 10
    assert body["total"] == 25
    assert body["pages"] == 3
    assert len(body["items"]) == 10


def test_page_size_maximum_is_accepted(client: TestClient) -> None:
    headers = auth_headers(client, "page4@example.com")

    response = client.get("/tasks", params={"page_size": 100}, headers=headers)

    assert response.status_code == 200


def test_page_size_over_maximum_is_rejected(client: TestClient) -> None:
    headers = auth_headers(client, "page5@example.com")

    response = client.get("/tasks", params={"page_size": 101}, headers=headers)

    assert response.status_code == 422


def test_invalid_page_is_rejected(client: TestClient) -> None:
    headers = auth_headers(client, "page6@example.com")

    response = client.get("/tasks", params={"page": 0}, headers=headers)

    assert response.status_code == 422


def test_invalid_page_size_is_rejected(client: TestClient) -> None:
    headers = auth_headers(client, "page7@example.com")

    response = client.get("/tasks", params={"page_size": 0}, headers=headers)

    assert response.status_code == 422


def test_empty_page_beyond_total_returns_no_items(client: TestClient) -> None:
    headers = auth_headers(client, "page8@example.com")
    project_id = create_project(client, headers)
    _create_n_tasks(client, headers, project_id, 5)

    response = client.get("/tasks", params={"page": 99}, headers=headers)

    body = response.json()
    assert body["items"] == []
    assert body["total"] == 5
    assert body["pages"] == 1


def test_total_and_pages_with_no_tasks(client: TestClient) -> None:
    headers = auth_headers(client, "page9@example.com")

    response = client.get("/tasks", headers=headers)

    body = response.json()
    assert body["total"] == 0
    assert body["pages"] == 0
    assert body["items"] == []


def test_pagination_has_no_duplicates_or_gaps_across_pages(client: TestClient) -> None:
    headers = auth_headers(client, "page10@example.com")
    project_id = create_project(client, headers)
    created_ids = set(_create_n_tasks(client, headers, project_id, 25))

    seen_ids: list[str] = []
    for page in (1, 2, 3):
        body = client.get(
            "/tasks", params={"page": page, "page_size": 10}, headers=headers
        ).json()
        seen_ids.extend(t["id"] for t in body["items"])

    assert len(seen_ids) == len(created_ids)
    assert set(seen_ids) == created_ids
