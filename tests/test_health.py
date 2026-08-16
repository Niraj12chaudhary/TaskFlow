from fastapi.testclient import TestClient


def test_health_check(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["components"]["api"] is True
    assert body["components"]["database"] is True
    assert body["components"]["redis"] is True


def test_health_check_stays_200_when_redis_is_down(
    client: TestClient, monkeypatch: object
) -> None:
    """Liveness must not fail just because a dependency is temporarily
    unreachable -- see the docstring on health_check(). The response body
    still reports the degraded component."""
    import app.cache.redis as redis_cache

    class _BrokenRedis:
        def ping(self) -> None:
            raise ConnectionError("simulated redis outage")

    monkeypatch.setattr(redis_cache, "redis_client", _BrokenRedis())

    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["components"]["redis"] is False
