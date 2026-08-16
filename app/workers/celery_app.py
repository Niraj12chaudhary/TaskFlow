from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery("taskflow", broker=settings.celery_broker_url, include=["app.workers.tasks"])

celery_app.conf.update(
    # Fire-and-forget processing jobs -- nothing ever reads a task's return
    # value, so there's no reason to spend Redis memory storing one.
    task_ignore_result=True,
    result_backend=None,
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "scan-overdue-tasks": {
            "task": "tasks.scan_overdue_tasks",
            "schedule": settings.celery_overdue_scan_interval_seconds,
        },
    },
)
