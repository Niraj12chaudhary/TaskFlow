from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from tests.conftest import auth_headers


def _sum_samples(text: str, metric_name: str) -> float:
    """Sums every sample of a metric across all label combinations --
    tests check the *change* in this total, not its absolute value, since
    the underlying Prometheus registry is a single process-global object
    shared across the whole test run (not reset per test).

    Matches on each *sample's* name, not the family's: the parser strips
    counters' "_total" suffix onto `family.name` (e.g. "http_requests") per
    the OpenMetrics convention, while the actual exposed sample retains it
    ("http_requests_total") -- matching metric_name against family.name
    would silently find nothing for any counter.
    """
    total = 0.0
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == metric_name:
                total += sample.value
    return total


def _metrics_text(client: TestClient) -> str:
    return client.get("/metrics").text


def test_metrics_endpoint_returns_successfully(client: TestClient) -> None:
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "http_requests_total" in response.text


def test_metrics_output_is_valid_prometheus_format(client: TestClient) -> None:
    text = _metrics_text(client)

    # Raises on malformed exposition-format text; a successful, non-empty
    # parse is the assertion. Checked via family.type/name (counters lose
    # their "_total" suffix on family.name -- see _sum_samples) rather than
    # sample names, to also confirm each is exposed as the correct metric
    # type (counter/histogram), not just present as text.
    families = {f.name: f.type for f in text_string_to_metric_families(text)}

    assert families.get("http_requests") == "counter"
    assert families.get("http_request_duration_seconds") == "histogram"
    assert families.get("http_errors") == "counter"


def test_request_count_increases_after_api_requests(client: TestClient) -> None:
    before = _sum_samples(_metrics_text(client), "http_requests_total")

    client.get("/")
    client.get("/")
    client.get("/")

    after = _sum_samples(_metrics_text(client), "http_requests_total")
    assert after - before == 3


def test_error_count_increases_after_error_response(client: TestClient) -> None:
    before = _sum_samples(_metrics_text(client), "http_errors_total")

    response = client.get("/tasks/00000000-0000-0000-0000-000000000000")  # no auth -> 4xx
    assert response.status_code >= 400

    after = _sum_samples(_metrics_text(client), "http_errors_total")
    assert after - before == 1


def test_error_count_does_not_increase_after_success_response(client: TestClient) -> None:
    before = _sum_samples(_metrics_text(client), "http_errors_total")

    response = client.get("/")
    assert response.status_code == 200

    after = _sum_samples(_metrics_text(client), "http_errors_total")
    assert after == before


def test_health_and_metrics_endpoints_are_excluded_from_request_metrics(
    client: TestClient,
) -> None:
    """Avoids the self-referential noise a monitoring system's own polling
    of /health and /metrics would otherwise add to "requests by route"."""
    client.get("/health")
    before = _sum_samples(_metrics_text(client), "http_requests_total")

    client.get("/health")
    client.get("/metrics")

    after = _sum_samples(_metrics_text(client), "http_requests_total")
    assert after == before


def test_metrics_do_not_expose_sensitive_information(client: TestClient) -> None:
    email = "metrics_secret_probe@example.com"
    password = "super-secret-password-123"
    headers = auth_headers(client, email, password)
    token = headers["Authorization"].split(" ", 1)[1]

    text = _metrics_text(client)

    assert email not in text
    assert password not in text
    assert token not in text
    assert "password" not in text.lower()
    assert "authorization" not in text.lower()
