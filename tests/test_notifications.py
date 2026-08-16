import threading
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.notification import Notification, NotificationType
from app.models.project import Project
from app.models.task import Task
from app.models.user import User
from app.services import notification_service
from app.workers.tasks import scan_overdue_tasks
from tests.conftest import auth_headers, create_project, create_task, engine


def _current_user_id(client: TestClient, headers: dict) -> uuid.UUID:
    return uuid.UUID(client.get("/auth/me", headers=headers).json()["id"])


def _iso(dt: datetime) -> str:
    return dt.isoformat()


YESTERDAY = _iso(datetime.now(UTC) - timedelta(days=1))
TOMORROW = _iso(datetime.now(UTC) + timedelta(days=1))


class TestReassignmentNotifications:
    def test_reassignment_creates_notification_for_new_assignee(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign1_owner@example.com")
        assignee_headers = auth_headers(client, "reassign1_assignee@example.com")
        assignee_id = _current_user_id(client, assignee_headers)
        project_id = create_project(client, owner_headers)
        task = create_task(client, owner_headers, project_id)

        response = client.patch(
            f"/tasks/{task['id']}",
            json={"assignee_id": str(assignee_id)},
            headers=owner_headers,
        )

        assert response.status_code == 200
        assert response.json()["assignee_id"] == str(assignee_id)
        notifications = (
            db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).all()
        )
        assert len(notifications) == 1
        assert notifications[0].type == NotificationType.TASK_REASSIGNED

    def test_no_notification_when_unrelated_field_updated(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign2_owner@example.com")
        project_id = create_project(client, owner_headers)
        task = create_task(client, owner_headers, project_id, title="Old title")

        response = client.patch(
            f"/tasks/{task['id']}", json={"title": "New title"}, headers=owner_headers
        )

        assert response.status_code == 200
        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 0

    def test_no_notification_when_same_assignee_supplied(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign3_owner@example.com")
        assignee_headers = auth_headers(client, "reassign3_assignee@example.com")
        assignee_id = _current_user_id(client, assignee_headers)
        project_id = create_project(client, owner_headers)
        task = create_task(client, owner_headers, project_id, assignee_id=str(assignee_id))

        response = client.patch(
            f"/tasks/{task['id']}",
            json={"assignee_id": str(assignee_id)},
            headers=owner_headers,
        )

        assert response.status_code == 200
        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 0

    def test_no_notification_when_task_created_with_initial_assignee(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign4_owner@example.com")
        assignee_headers = auth_headers(client, "reassign4_assignee@example.com")
        assignee_id = _current_user_id(client, assignee_headers)
        project_id = create_project(client, owner_headers)
        task = create_task(client, owner_headers, project_id, assignee_id=str(assignee_id))

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 0

    def test_no_notification_when_assignee_cleared(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign5_owner@example.com")
        assignee_headers = auth_headers(client, "reassign5_assignee@example.com")
        assignee_id = _current_user_id(client, assignee_headers)
        project_id = create_project(client, owner_headers)
        task = create_task(client, owner_headers, project_id, assignee_id=str(assignee_id))

        response = client.patch(
            f"/tasks/{task['id']}", json={"assignee_id": None}, headers=owner_headers
        )

        assert response.status_code == 200
        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 0

    def test_notification_recipient_is_new_assignee_not_owner_or_old_assignee(
        self, client: TestClient, db_session: Session
    ) -> None:
        owner_headers = auth_headers(client, "reassign6_owner@example.com")
        owner_id = _current_user_id(client, owner_headers)
        old_assignee_headers = auth_headers(client, "reassign6_old@example.com")
        old_assignee_id = _current_user_id(client, old_assignee_headers)
        new_assignee_headers = auth_headers(client, "reassign6_new@example.com")
        new_assignee_id = _current_user_id(client, new_assignee_headers)
        project_id = create_project(client, owner_headers)
        task = create_task(
            client, owner_headers, project_id, assignee_id=str(old_assignee_id)
        )

        client.patch(
            f"/tasks/{task['id']}",
            json={"assignee_id": str(new_assignee_id)},
            headers=owner_headers,
        )

        notifications = (
            db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).all()
        )
        assert len(notifications) == 1
        assert notifications[0].user_id == new_assignee_id
        assert notifications[0].user_id != owner_id
        assert notifications[0].user_id != old_assignee_id

    def test_reassignment_notification_idempotent_on_duplicate_event(
        self, db_session: Session
    ) -> None:
        """Simulates a Celery redelivery of the exact same event (same
        event_id): calling the service function twice with identical
        arguments must yield exactly one notification, enforced by the
        database, not a prior in-memory check."""
        owner = User(email="reassign7_owner@example.com", password_hash="x")
        db_session.add(owner)
        db_session.flush()
        project = Project(name="P", owner_id=owner.id)
        db_session.add(project)
        db_session.flush()
        task = Task(project_id=project.id, title="T")
        db_session.add(task)
        db_session.flush()
        event_id = uuid.uuid4()

        first = notification_service.create_reassignment_notification(
            db_session, task_id=task.id, new_assignee_id=owner.id, event_id=event_id
        )
        second = notification_service.create_reassignment_notification(
            db_session, task_id=task.id, new_assignee_id=owner.id, event_id=event_id
        )

        assert first is not None
        assert second is None
        count = db_session.query(Notification).filter_by(task_id=task.id).count()
        assert count == 1


def _create_task_with_due_date(
    client: TestClient,
    headers: dict,
    project_id: str,
    due_date_iso: str,
    status: str = "todo",
    **overrides: object,
) -> dict:
    return create_task(
        client, headers, project_id, due_date=due_date_iso, status=status, **overrides
    )


class TestOverdueNotifications:
    def test_overdue_task_generates_notification(
        self, client: TestClient, db_session: Session
    ) -> None:
        headers = auth_headers(client, "overdue1@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY)

        found = notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC))
        created = [
            notification_service.create_overdue_notification(db_session, task=t) for t in found
        ]

        assert any(str(t.id) == task["id"] for t in found)
        notifications = (
            db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).all()
        )
        assert len(notifications) == 1
        assert notifications[0].type == NotificationType.TASK_OVERDUE
        assert any(n is not None for n in created)

    def test_done_task_is_ignored(self, client: TestClient, db_session: Session) -> None:
        headers = auth_headers(client, "overdue2@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY, status="done")

        found = notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC))

        assert not any(str(t.id) == task["id"] for t in found)
        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 0

    def test_future_task_is_ignored(self, client: TestClient, db_session: Session) -> None:
        headers = auth_headers(client, "overdue3@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, TOMORROW)

        found = notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC))

        assert not any(str(t.id) == task["id"] for t in found)

    def test_overdue_scan_is_idempotent_across_repeated_runs(
        self, client: TestClient, db_session: Session
    ) -> None:
        headers = auth_headers(client, "overdue4@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY)

        def run_scan() -> None:
            now = datetime.now(UTC)
            for t in notification_service.find_overdue_tasks(db_session, now=now):
                notification_service.create_overdue_notification(db_session, task=t)

        run_scan()
        run_scan()
        run_scan()

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 1

    def test_multiple_overdue_tasks_each_get_a_notification(
        self, client: TestClient, db_session: Session
    ) -> None:
        headers = auth_headers(client, "overdue5@example.com")
        project_id = create_project(client, headers)
        tasks = [
            _create_task_with_due_date(client, headers, project_id, YESTERDAY, title=f"T{i}")
            for i in range(3)
        ]

        now = datetime.now(UTC)
        for t in notification_service.find_overdue_tasks(db_session, now=now):
            notification_service.create_overdue_notification(db_session, task=t)

        for task in tasks:
            count = (
                db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
            )
            assert count == 1

    def test_completing_task_after_overdue_notification_does_not_delete_it(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Notifications represent events that happened; marking the task
        done afterward doesn't retroactively erase the historical record."""
        headers = auth_headers(client, "overdue6@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY)
        now = datetime.now(UTC)
        for t in notification_service.find_overdue_tasks(db_session, now=now):
            notification_service.create_overdue_notification(db_session, task=t)

        client.patch(f"/tasks/{task['id']}", json={"status": "done"}, headers=headers)

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 1

    def test_due_date_change_to_new_overdue_value_creates_a_new_notification(
        self, client: TestClient, db_session: Session
    ) -> None:
        """A due_date change to a *different* overdue value is a distinct
        event -- event_key is keyed on the due_date value itself, so this
        must produce a second notification, not be treated as a duplicate
        of the first."""
        headers = auth_headers(client, "overdue7@example.com")
        project_id = create_project(client, headers)
        earlier = _iso(datetime.now(UTC) - timedelta(days=5))
        task = _create_task_with_due_date(client, headers, project_id, earlier)
        now = datetime.now(UTC)
        for t in notification_service.find_overdue_tasks(db_session, now=now):
            notification_service.create_overdue_notification(db_session, task=t)

        later_but_still_overdue = _iso(datetime.now(UTC) - timedelta(hours=1))
        client.patch(
            f"/tasks/{task['id']}",
            json={"due_date": later_but_still_overdue},
            headers=headers,
        )
        for t in notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC)):
            notification_service.create_overdue_notification(db_session, task=t)

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 2

    def test_due_date_reverted_to_a_prior_overdue_value_is_treated_as_the_same_event(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Documented, intentional limitation: event_key is keyed only on
        the due_date *value*, not a change-history/version counter, so
        reverting to a due_date this task was overdue under before does not
        generate a second notification. See README "Background jobs" /
        notification_service.create_overdue_notification's docstring."""
        headers = auth_headers(client, "overdue8@example.com")
        project_id = create_project(client, headers)
        original_due_date = YESTERDAY
        task = _create_task_with_due_date(client, headers, project_id, original_due_date)
        now = datetime.now(UTC)
        for t in notification_service.find_overdue_tasks(db_session, now=now):
            notification_service.create_overdue_notification(db_session, task=t)

        far_future = TOMORROW
        client.patch(f"/tasks/{task['id']}", json={"due_date": far_future}, headers=headers)
        client.patch(
            f"/tasks/{task['id']}", json={"due_date": original_due_date}, headers=headers
        )
        for t in notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC)):
            notification_service.create_overdue_notification(db_session, task=t)

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 1

    def test_unassigned_overdue_task_notifies_project_owner(
        self, client: TestClient, db_session: Session
    ) -> None:
        headers = auth_headers(client, "overdue9@example.com")
        owner_id = _current_user_id(client, headers)
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY)

        for t in notification_service.find_overdue_tasks(db_session, now=datetime.now(UTC)):
            notification_service.create_overdue_notification(db_session, task=t)

        notification = (
            db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).one()
        )
        assert notification.user_id == owner_id

    def test_scan_overdue_tasks_celery_task_runs_end_to_end(
        self, client: TestClient, db_session: Session, celery_eager: None
    ) -> None:
        """A real (eager-mode) invocation of the actual Celery task
        function, not just the service functions it calls -- proves the
        task itself is wired up correctly (session lifecycle, logging,
        calling the right service functions)."""
        headers = auth_headers(client, "overdue10@example.com")
        project_id = create_project(client, headers)
        task = _create_task_with_due_date(client, headers, project_id, YESTERDAY)

        scan_overdue_tasks.delay()

        count = db_session.query(Notification).filter_by(task_id=uuid.UUID(task["id"])).count()
        assert count == 1


def test_redis_cache_still_invalidated_after_reassignment_mutation(
    client: TestClient,
) -> None:
    """Regression: Phase 5's Celery integration must not break Phase 4's
    cache invalidation on task mutation."""
    owner_headers = auth_headers(client, "cacheregress@example.com")
    assignee_headers = auth_headers(client, "cacheregress_assignee@example.com")
    assignee_id = _current_user_id(client, assignee_headers)
    project_id = create_project(client, owner_headers)
    task = create_task(client, owner_headers, project_id, title="Cache me")

    client.get("/tasks", headers=owner_headers)  # populate cache

    client.patch(
        f"/tasks/{task['id']}",
        json={"assignee_id": str(assignee_id)},
        headers=owner_headers,
    )

    response = client.get("/tasks", headers=owner_headers)
    body = response.json()
    matching = [t for t in body["items"] if t["id"] == task["id"]]
    assert len(matching) == 1
    assert matching[0]["assignee_id"] == str(assignee_id)


def test_concurrent_duplicate_notification_prevented_by_db_constraint() -> None:
    """Bypasses the per-test rolled-back transaction entirely: several
    threads, each on its own real connection, race to insert a Notification
    with the identical event_key -- simulating multiple Celery workers
    processing a redelivered/duplicated job concurrently. Exactly one must
    succeed, enforced by Notification.event_key's UNIQUE constraint, not by
    any prior SELECT/application-level check (none of these threads perform
    one). Since this writes real, committed rows, it cleans up after itself.
    """
    session_factory = sessionmaker(bind=engine, future=True)
    setup_db = session_factory()
    owner = User(email=f"race_{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
    setup_db.add(owner)
    setup_db.flush()
    project = Project(name="Race", owner_id=owner.id)
    setup_db.add(project)
    setup_db.flush()
    task = Task(project_id=project.id, title="Race task")
    setup_db.add(task)
    setup_db.commit()
    owner_id, project_id, task_id = owner.id, project.id, task.id
    setup_db.close()

    event_key = f"reassignment:{task_id}:{owner_id}:{uuid.uuid4()}"
    outcomes: list[str] = []
    lock = threading.Lock()

    def attempt() -> None:
        session = session_factory()
        try:
            session.add(
                Notification(
                    user_id=owner_id,
                    task_id=task_id,
                    type=NotificationType.TASK_REASSIGNED,
                    message="race",
                    event_key=event_key,
                )
            )
            session.commit()
            outcome = "success"
        except IntegrityError:
            session.rollback()
            outcome = "duplicate_rejected"
        finally:
            session.close()
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=attempt) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    try:
        assert outcomes.count("success") == 1
        assert outcomes.count("duplicate_rejected") == 4
    finally:
        cleanup_db = session_factory()
        cleanup_db.query(Notification).filter_by(event_key=event_key).delete()
        cleanup_db.query(Task).filter_by(id=task_id).delete()
        cleanup_db.query(Project).filter_by(id=project_id).delete()
        cleanup_db.query(User).filter_by(id=owner_id).delete()
        cleanup_db.commit()
        cleanup_db.close()
