import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.notification import Notification
    from app.models.project import Project
    from app.models.user import User


class TaskStatus(enum.StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"

    # (project_id, created_at) below is a superset of a plain project_id
    # index (leftmost-prefix rule) and additionally lets Postgres satisfy
    # "WHERE project_id = X ORDER BY created_at" from a single index scan --
    # the exact shape of GET /projects/{id}/tasks -- so there's no separate
    # single-column project_id index.
    __table_args__ = (Index("ix_tasks_project_id_created_at", "project_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # A task cannot outlive its project.
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Native Postgres enum enforces the todo/in_progress/done constraint at
    # the database level, not just in application code. Indexed because
    # GET /tasks filtering by status is a stated future requirement.
    status: Mapped[TaskStatus] = mapped_column(
        Enum(
            TaskStatus,
            name="task_status",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=TaskStatus.TODO,
        server_default=TaskStatus.TODO.value,
        index=True,
    )

    # Unassigned tasks are allowed; if the assignee is deleted the task is
    # unassigned rather than deleted (SET NULL), since a task belongs to its
    # project, not to whoever happens to be assigned. Indexed for the future
    # "filter by assignee" requirement.
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Indexed for the future "filter by due date range" requirement.
    due_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    project: Mapped["Project"] = relationship(back_populates="tasks")
    assignee: Mapped["User | None"] = relationship(
        back_populates="assigned_tasks", foreign_keys=[assignee_id]
    )
    notifications: Mapped[list["Notification"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
