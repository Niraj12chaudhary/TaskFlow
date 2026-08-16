import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import OperationalError

from app.db.session import session_scope
from app.services import notification_service
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

# Bounded retries for transient failures (DB/broker connectivity) only --
# a task that's simply missing, or a duplicate event, isn't retried: both
# are handled as normal outcomes by notification_service, not exceptions.
_MAX_RETRIES = 3
_RETRY_BACKOFF_SECONDS = 10


@celery_app.task(name="tasks.send_reassignment_notification", bind=True, max_retries=_MAX_RETRIES)
def send_reassignment_notification(
    self, task_id: str, new_assignee_id: str, event_id: str
) -> None:
    logger.info(
        "reassignment notification job started task_id=%s assignee_id=%s", task_id, new_assignee_id
    )
    try:
        with session_scope() as db:
            notification_service.create_reassignment_notification(
                db,
                task_id=uuid.UUID(task_id),
                new_assignee_id=uuid.UUID(new_assignee_id),
                event_id=uuid.UUID(event_id),
            )
    except OperationalError as exc:
        logger.warning(
            "reassignment notification job failed (transient), retrying "
            "task_id=%s attempt=%d",
            task_id,
            self.request.retries,
            exc_info=True,
        )
        raise self.retry(exc=exc, countdown=_RETRY_BACKOFF_SECONDS) from exc


@celery_app.task(name="tasks.scan_overdue_tasks", bind=True, max_retries=_MAX_RETRIES)
def scan_overdue_tasks(self) -> None:
    """Runs on Celery Beat's schedule (see celery_app.py). Safe to run
    repeatedly/concurrently -- overlapping runs may both attempt to create
    the same overdue notification, but the database's UNIQUE constraint on
    Notification.event_key (via notification_service._create_if_new)
    guarantees only one survives.
    """
    logger.info("overdue scan started")
    try:
        with session_scope() as db:
            now = datetime.now(UTC)
            tasks = notification_service.find_overdue_tasks(db, now=now)
            created = sum(
                1
                for task in tasks
                if notification_service.create_overdue_notification(db, task=task) is not None
            )
            logger.info("overdue scan completed checked=%d created=%d", len(tasks), created)
    except OperationalError as exc:
        logger.warning(
            "overdue scan failed (transient), retrying attempt=%d",
            self.request.retries,
            exc_info=True,
        )
        raise self.retry(exc=exc, countdown=_RETRY_BACKOFF_SECONDS) from exc


def queue_reassignment_notification(task_id: uuid.UUID, new_assignee_id: uuid.UUID) -> None:
    """Called from the task-update route after the DB commit has already
    succeeded (see app/api/routes/tasks.py). A fresh event_id is minted for
    *this* reassignment; if Celery redelivers/retries this exact job, the
    same event_id travels with it, so notification_service's idempotency
    check collapses retries into one notification -- while a separate later
    reassignment (even to the same user) gets its own event_id and is free
    to notify again.

    Broker/enqueue failures are caught and logged rather than raised: the
    task mutation already committed successfully and must not be treated as
    failed just because queuing its notification didn't work. See README
    "Background jobs" for this tradeoff.
    """
    event_id = uuid.uuid4()
    try:
        send_reassignment_notification.delay(str(task_id), str(new_assignee_id), str(event_id))
    except Exception:
        logger.warning(
            "failed to queue reassignment notification task_id=%s assignee_id=%s",
            task_id,
            new_assignee_id,
            exc_info=True,
        )
