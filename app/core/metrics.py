import time
from collections.abc import Awaitable, Callable

from prometheus_client import Counter, Histogram
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

# Labels are method/path-template/status only -- deliberately never a
# user/task/project id, email, or any other unbounded value, which would
# make each of these grow without limit (a new label combination per
# distinct value seen). "path" is the route's registered template (e.g.
# "/tasks/{task_id}"), not the resolved URL, so it stays a small, fixed set
# matching the number of routes rather than the number of resources.
REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)
REQUEST_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "path"],
)
ERROR_COUNT = Counter(
    "http_errors_total",
    "Total HTTP requests that returned a 4xx or 5xx response",
    ["method", "path", "status"],
)

# /health and /metrics are polled automatically (by orchestrators/scrapers),
# not real application traffic -- counting them would mix a near-constant
# background poll rate into "requests by route", which is exactly the kind
# of self-referential noise the metrics endpoint should avoid creating.
_EXCLUDED_PATHS = {"/health", "/metrics"}

# FastAPI's built-in docs endpoints are real, low-cardinality, working
# routes, but -- unlike every route added through an APIRouter -- they
# don't populate request.scope["route"], so without this they'd fall into
# the same "unmatched" bucket as genuine 404s/bot traffic. Listed by exact
# path (not pattern-matched) since this is the fixed, framework-defined set
# for this app's default docs_url/redoc_url/openapi_url.
_KNOWN_UNROUTED_PATHS = {"/docs", "/redoc", "/openapi.json"}


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)

        if request.url.path in _EXCLUDED_PATHS:
            return response

        # Populated onto request.scope by routing, which happens as part of
        # call_next() -- read only after awaiting it. Requests that matched
        # no route at all (arbitrary/bot traffic) fall back to a single
        # "unmatched" label instead of the raw path, so they can't create
        # unbounded distinct label values either.
        route = request.scope.get("route")
        if route is not None:
            path = route.path
        elif request.url.path in _KNOWN_UNROUTED_PATHS:
            path = request.url.path
        else:
            path = "unmatched"
        method = request.method
        status = str(response.status_code)

        REQUEST_COUNT.labels(method=method, path=path, status=status).inc()
        REQUEST_LATENCY.labels(method=method, path=path).observe(time.perf_counter() - start)
        if response.status_code >= 400:
            ERROR_COUNT.labels(method=method, path=path, status=status).inc()

        return response
