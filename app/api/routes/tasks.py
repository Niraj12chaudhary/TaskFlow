import math
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.schemas.task import TaskCreate, TaskFilters, TaskListResponse, TaskRead, TaskUpdate
from app.services import project_service, task_service

# Two routers because the assignment calls for two URL shapes (project-scoped
# creation/listing, and flat /tasks for retrieval/update/delete/global
# listing) -- both share the same service functions, so there's no
# duplicated query logic underneath.
project_tasks_router = APIRouter(prefix="/projects/{project_id}/tasks", tags=["tasks"])
tasks_router = APIRouter(prefix="/tasks", tags=["tasks"])


def get_task_filters(
    status_: TaskStatus | None = Query(default=None, alias="status"),
    assignee_id: uuid.UUID | None = Query(default=None),
    due_date_from: datetime | None = Query(default=None),
    due_date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> TaskFilters:
    for label, value in (("due_date_from", due_date_from), ("due_date_to", due_date_to)):
        if value is not None and value.tzinfo is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{label} must include a timezone offset (e.g. ...Z or +00:00)",
            )
    if due_date_from is not None and due_date_to is not None and due_date_from > due_date_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="due_date_from must not be after due_date_to",
        )
    return TaskFilters(
        status=status_,
        assignee_id=assignee_id,
        due_date_from=due_date_from,
        due_date_to=due_date_to,
        page=page,
        page_size=page_size,
    )


def _paginated_response(items: list[Task], total: int, filters: TaskFilters) -> TaskListResponse:
    pages = math.ceil(total / filters.page_size) if total else 0
    return TaskListResponse(
        items=[TaskRead.model_validate(task) for task in items],
        page=filters.page,
        page_size=filters.page_size,
        total=total,
        pages=pages,
    )


@project_tasks_router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_project_task(
    project_id: uuid.UUID,
    payload: TaskCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Task:
    project = project_service.get_owned_project(db, project_id, current_user.id)
    return task_service.create_task(db, project, payload)


@project_tasks_router.get("", response_model=TaskListResponse)
def list_project_tasks(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    filters: TaskFilters = Depends(get_task_filters),
) -> TaskListResponse:
    project_service.get_owned_project(db, project_id, current_user.id)
    items, total = task_service.list_tasks(db, current_user.id, filters, project_id=project_id)
    return _paginated_response(items, total, filters)


@tasks_router.get("", response_model=TaskListResponse)
def list_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    filters: TaskFilters = Depends(get_task_filters),
) -> TaskListResponse:
    items, total = task_service.list_tasks(db, current_user.id, filters)
    return _paginated_response(items, total, filters)


@tasks_router.get("/{task_id}", response_model=TaskRead)
def get_task(
    task_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Task:
    return task_service.get_task_for_owner(db, task_id, current_user.id)


@tasks_router.patch("/{task_id}", response_model=TaskRead)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Task:
    task = task_service.get_task_for_owner(db, task_id, current_user.id)
    return task_service.update_task(db, task, payload)


@tasks_router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    task = task_service.get_task_for_owner(db, task_id, current_user.id)
    task_service.delete_task(db, task)
