from fastapi.testclient import TestClient

from tests.conftest import auth_headers


def test_create_project(client: TestClient) -> None:
    headers = auth_headers(client, "owner@example.com")

    response = client.post(
        "/projects", json={"name": "Launch", "description": "Ship it"}, headers=headers
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Launch"
    assert body["description"] == "Ship it"
    assert "id" in body


def test_create_project_requires_authentication(client: TestClient) -> None:
    response = client.post("/projects", json={"name": "Launch"})

    assert response.status_code in (401, 403)


def test_list_projects_returns_only_own_projects(client: TestClient) -> None:
    headers_a = auth_headers(client, "a@example.com")
    headers_b = auth_headers(client, "b@example.com")
    client.post("/projects", json={"name": "A's project"}, headers=headers_a)
    client.post("/projects", json={"name": "B's project"}, headers=headers_b)

    response = client.get("/projects", headers=headers_a)

    assert response.status_code == 200
    names = [p["name"] for p in response.json()]
    assert names == ["A's project"]


def test_get_own_project(client: TestClient) -> None:
    headers = auth_headers(client, "owner2@example.com")
    project_id = client.post("/projects", json={"name": "Mine"}, headers=headers).json()["id"]

    response = client.get(f"/projects/{project_id}", headers=headers)

    assert response.status_code == 200
    assert response.json()["name"] == "Mine"


def test_update_own_project(client: TestClient) -> None:
    headers = auth_headers(client, "owner3@example.com")
    project_id = client.post("/projects", json={"name": "Old name"}, headers=headers).json()["id"]

    response = client.patch(
        f"/projects/{project_id}", json={"name": "New name"}, headers=headers
    )

    assert response.status_code == 200
    assert response.json()["name"] == "New name"


def test_delete_own_project(client: TestClient) -> None:
    headers = auth_headers(client, "owner4@example.com")
    project_id = client.post("/projects", json={"name": "Temp"}, headers=headers).json()["id"]

    delete_response = client.delete(f"/projects/{project_id}", headers=headers)
    get_response = client.get(f"/projects/{project_id}", headers=headers)

    assert delete_response.status_code == 204
    assert get_response.status_code == 404


def test_get_nonexistent_project_returns_404(client: TestClient) -> None:
    headers = auth_headers(client, "owner5@example.com")

    response = client.get(
        "/projects/00000000-0000-0000-0000-000000000000", headers=headers
    )

    assert response.status_code == 404


class TestAuthorizationBoundary:
    """User A owns a project; User B must be fully denied access to it."""

    def _create_project_for_a(self, client: TestClient) -> tuple[dict, dict, str]:
        headers_a = auth_headers(client, "userA@example.com")
        headers_b = auth_headers(client, "userB@example.com")
        project_id = client.post(
            "/projects", json={"name": "A's private project"}, headers=headers_a
        ).json()["id"]
        return headers_a, headers_b, project_id

    def test_user_b_cannot_view_user_a_project(self, client: TestClient) -> None:
        _, headers_b, project_id = self._create_project_for_a(client)

        response = client.get(f"/projects/{project_id}", headers=headers_b)

        assert response.status_code == 404

    def test_user_b_cannot_update_user_a_project(self, client: TestClient) -> None:
        _, headers_b, project_id = self._create_project_for_a(client)

        response = client.patch(
            f"/projects/{project_id}", json={"name": "Hijacked"}, headers=headers_b
        )

        assert response.status_code == 404

    def test_user_b_cannot_delete_user_a_project(self, client: TestClient) -> None:
        headers_a, headers_b, project_id = self._create_project_for_a(client)

        response = client.delete(f"/projects/{project_id}", headers=headers_b)
        still_there = client.get(f"/projects/{project_id}", headers=headers_a)

        assert response.status_code == 404
        assert still_there.status_code == 200

    def test_user_a_retains_full_access_to_own_project(self, client: TestClient) -> None:
        headers_a, _, project_id = self._create_project_for_a(client)

        get_response = client.get(f"/projects/{project_id}", headers=headers_a)
        patch_response = client.patch(
            f"/projects/{project_id}", json={"name": "Still A's"}, headers=headers_a
        )
        delete_response = client.delete(f"/projects/{project_id}", headers=headers_a)

        assert get_response.status_code == 200
        assert patch_response.status_code == 200
        assert delete_response.status_code == 204
