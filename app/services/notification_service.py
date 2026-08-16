import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.notification import Notification, NotificationType
from app.models.task import Task, TaskStatus

logger = logging.getLogger(__name__)


def _create_if_new(
    db: Session,
    *,
    user_id: uuid.UUID,
    task_id: uuid.UUID,
    notification_type: NotificationType,
    message: str,
    event_key: str,
) -> Notification | None:
    """Inserts a notification for this exact event_key, or does nothing if
    one already exists.

    The UNIQUE constraint on Notification.event_key (not this function's own
    "insert and see what happens" logic) is what actually prevents
    duplicates: two Celery workers racing to process the same event will
    both attempt this insert, but Postgres guarantees only one succeeds. A
    SELECT-then-INSERT precheck alone cannot make that guarantee under
    concurrency -- both workers could pass the SELECT before either INSERTs.
    """
    notification = Notification(
        user_id=user_id,
        task_id=task_id,
        type=notification_type,
        message=message,
        event_key=event_key,
    )
    db.add(notification)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        logger.info("duplicate notification ignored, event_key=%s", event_key)
        return None
    db.refresh(notification)
    logger.info(
        "notification created type=%s recipient=%s task_id=%s",
        notification_type.value,
        user_id,
        task_id,
    )
    return notification


def create_reassignment_notification(
    db: Session, *, task_id: uuid.UUID, new_assignee_id: uuid.UUID, event_id: uuid.UUID
) -> Notification | None:
    """event_key includes event_id (generated once, when the reassignment
    was detected in the route -- see app/workers/tasks.py) so a Celery retry
    of *this* delivery reuses the same key (idempotent), while a genuinely
    separate later reassignment gets a fresh event_id and is free to notify
    again, even to the same assignee.
    """
    task = db.get(Task, task_id)
    if task is None:
        # Task was deleted between the mutation and this job running.
        # Nothing to notify about; not a failure worth retrying.
        logger.info("reassignment notification skipped, task not found task_id=%s", task_id)
        return None

    event_key = f"reassignment:{task_id}:{new_assignee_id}:{event_id}"
    message = f'You were assigned to task "{task.title}"'
    return _create_if_new(
        db,
        user_id=new_assignee_id,
        task_id=task_id,
        notification_type=NotificationType.TASK_REASSIGNED,
        message=message,
        event_key=event_key,
    )


def find_overdue_tasks(db: Session, *, now: datetime) -> list[Task]:
    """Tasks whose due_date has passed and that aren't done -- computed
    entirely in the WHERE clause, not by fetching every task and filtering
    in Python. `project` is eagerly loaded (one extra query, not one per
    task) since create_overdue_notification needs project.owner_id as the
    fallback recipient for unassigned tasks.
    """
    stmt = (
        select(Task)
        .options(selectinload(Task.project))
        .where(Task.due_date < now, Task.status != TaskStatus.DONE)
    )
    return list(db.scalars(stmt))


def create_overdue_notification(db: Session, *, task: Task) -> Notification | None:
    """event_key is keyed on the task's *current* due_date value, not just
    task_id -- due_date is the natural identity of "which overdue event is
    this". This means:
      - repeated scans while due_date is unchanged -> same event_key ->
        idempotent (only the first scan's insert succeeds).
      - due_date changes and the task becomes overdue again under the *new*
        due_date -> a different event_key -> a legitimate new notification.
      - reverting due_date back to a value it held before is treated as the
        same historical event and won't re-notify -- documented as an
        accepted limitation in the README (an intentionally simple design,
        not a due-date change log).
    """
    if task.due_date is None:
        return None

    recipient_id = task.assignee_id if task.assignee_id is not None else task.project.owner_id
    event_key = f"overdue:{task.id}:{task.due_date.isoformat()}"
    message = f'Task "{task.title}" is overdue (was due {task.due_date.isoformat()})'
    return _create_if_new(
        db,
        user_id=recipient_id,
        task_id=task.id,
        notification_type=NotificationType.TASK_OVERDUE,
        message=message,
        event_key=event_key,
    )
