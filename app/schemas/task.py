import uuid
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.task import TaskStatus


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    assignee_id: uuid.UUID | None = None
    due_date: datetime | None = None

    @field_validator("due_date")
    @classmethod
    def due_date_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("due_date must include a timezone offset (e.g. ...Z or +00:00)")
        return value


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus | None = None
    assignee_id: uuid.UUID | None = None
    due_date: datetime | None = None

    @field_validator("due_date")
    @classmethod
    def due_date_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("due_date must include a timezone offset (e.g. ...Z or +00:00)")
        return value


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    description: str | None
    status: TaskStatus
    assignee_id: uuid.UUID | None
    due_date: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskListResponse(BaseModel):
    items: list[TaskRead]
    page: int
    page_size: int
    total: int
    pages: int


@dataclass(frozen=True)
class TaskFilters:
    """Parsed/validated GET /tasks query parameters. Not a request body
    schema -- built by the get_task_filters dependency in api/routes/tasks.py
    and passed straight through to task_service.list_tasks."""

    status: TaskStatus | None = None
    assignee_id: uuid.UUID | None = None
    due_date_from: datetime | None = None
    due_date_to: datetime | None = None
    page: int = 1
    page_size: int = 20
