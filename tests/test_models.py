import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.notification import Notification, NotificationType
from app.models.project import Project
from app.models.task import Task, TaskStatus
from app.models.user import User


def _make_user(db_session: Session, email: str = "model@example.com") -> User:
    user = User(email=email, password_hash="not-a-real-hash")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_email_unique_constraint(db_session: Session) -> None:
    _make_user(db_session, "unique@example.com")
    db_session.add(User(email="unique@example.com", password_hash="x"))

    with pytest.raises(IntegrityError):
        db_session.commit()


def test_deleting_user_cascades_to_owned_projects(db_session: Session) -> None:
    owner = _make_user(db_session, "owner@example.com")
    db_session.add(Project(name="P", owner_id=owner.id))
    db_session.commit()

    db_session.delete(owner)
    db_session.commit()

    assert db_session.query(Project).count() == 0


def test_deleting_project_cascades_to_tasks(db_session: Session) -> None:
    owner = _make_user(db_session, "owner2@example.com")
    project = Project(name="P", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    db_session.add(Task(project_id=project.id, title="T"))
    db_session.commit()

    db_session.delete(project)
    db_session.commit()

    assert db_session.query(Task).count() == 0


def test_deleting_assignee_unassigns_task_instead_of_deleting_it(db_session: Session) -> None:
    owner = _make_user(db_session, "owner3@example.com")
    assignee = _make_user(db_session, "assignee@example.com")
    project = Project(name="P", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    task = Task(project_id=project.id, title="T", assignee_id=assignee.id)
    db_session.add(task)
    db_session.commit()
    task_id = task.id

    db_session.delete(assignee)
    db_session.commit()

    surviving_task = db_session.get(Task, task_id)
    assert surviving_task is not None
    assert surviving_task.assignee_id is None


def test_deleting_task_cascades_to_notifications(db_session: Session) -> None:
    owner = _make_user(db_session, "owner4@example.com")
    project = Project(name="P", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    task = Task(project_id=project.id, title="T")
    db_session.add(task)
    db_session.commit()
    db_session.add(
        Notification(
            user_id=owner.id,
            task_id=task.id,
            type=NotificationType.TASK_OVERDUE,
            message="Task is overdue",
            event_key=f"overdue:{task.id}:test",
        )
    )
    db_session.commit()

    db_session.delete(task)
    db_session.commit()

    assert db_session.query(Notification).count() == 0


def test_task_status_defaults_to_todo(db_session: Session) -> None:
    owner = _make_user(db_session, "owner5@example.com")
    project = Project(name="P", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    task = Task(project_id=project.id, title="T")
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    assert task.status == TaskStatus.TODO


def test_task_status_rejects_invalid_value(db_session: Session) -> None:
    owner = _make_user(db_session, "owner6@example.com")
    project = Project(name="P", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()

    with pytest.raises(Exception):  # noqa: B017  -- driver/ORM-level enum rejection, not our code
        db_session.execute(
            Task.__table__.insert().values(
                project_id=project.id, title="bad", status="not_a_status"
            )
        )
        db_session.commit()
