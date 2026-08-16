from fastapi import FastAPI

from app.api.routes import auth, health, metrics, projects, root, tasks
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.metrics import MetricsMiddleware

configure_logging()

settings = get_settings()

app = FastAPI(title=settings.app_name)

app.add_middleware(MetricsMiddleware)

app.include_router(root.router)
app.include_router(health.router)
app.include_router(metrics.router)
app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(tasks.project_tasks_router)
app.include_router(tasks.tasks_router)
