from collections.abc import Callable

from fastapi import APIRouter

router = APIRouter(tags=["health"])

# Each check returns (component_name, is_healthy). Phase 1 only verifies the API
# process itself; future phases can append database/Redis checks here without
# changing the endpoint's shape.
HealthCheck = Callable[[], tuple[str, bool]]


def _api_check() -> tuple[str, bool]:
    return "api", True


_CHECKS: list[HealthCheck] = [_api_check]


@router.get("/health")
def health_check() -> dict[str, object]:
    components = dict(check() for check in _CHECKS)
    healthy = all(components.values())
    return {
        "status": "ok" if healthy else "degraded",
        "components": components,
    }
