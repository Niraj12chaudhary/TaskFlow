from fastapi.testclient import TestClient

from tests.conftest import login, signup


def test_signup_creates_user(client: TestClient) -> None:
    response = signup(client, "new@example.com", "password123")

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "new@example.com"
    assert "id" in body
    assert "password" not in body
    assert "password_hash" not in body


def test_signup_normalizes_email(client: TestClient) -> None:
    response = signup(client, "  Mixed.Case@Example.com  ", "password123")

    assert response.status_code == 201
    assert response.json()["email"] == "mixed.case@example.com"


def test_signup_rejects_duplicate_email(client: TestClient) -> None:
    signup(client, "dup@example.com", "password123")

    response = signup(client, "dup@example.com", "password123")

    assert response.status_code == 409


def test_signup_rejects_duplicate_email_case_insensitively(client: TestClient) -> None:
    signup(client, "dup2@example.com", "password123")

    response = signup(client, "DUP2@EXAMPLE.COM", "password123")

    assert response.status_code == 409


def test_login_returns_access_token(client: TestClient) -> None:
    signup(client, "login@example.com", "password123")

    response = login(client, "login@example.com", "password123")

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str) and body["access_token"]


def test_login_rejects_incorrect_password(client: TestClient) -> None:
    signup(client, "wrongpw@example.com", "password123")

    response = login(client, "wrongpw@example.com", "not-the-password")

    assert response.status_code == 401


def test_login_rejects_unknown_email(client: TestClient) -> None:
    response = login(client, "nobody@example.com", "password123")

    assert response.status_code == 401


def test_me_requires_authentication(client: TestClient) -> None:
    response = client.get("/auth/me")

    assert response.status_code in (401, 403)


def test_me_rejects_invalid_token(client: TestClient) -> None:
    response = client.get("/auth/me", headers={"Authorization": "Bearer not-a-real-token"})

    assert response.status_code == 401


def test_me_returns_current_user_without_password(client: TestClient) -> None:
    signup(client, "me@example.com", "password123")
    token = login(client, "me@example.com", "password123").json()["access_token"]

    response = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "me@example.com"
    assert "password" not in body
    assert "password_hash" not in body
