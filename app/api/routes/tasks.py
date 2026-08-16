import math
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.cache import task_cache
from app.db.session import get_db
from app.models.task import Task, TaskStatus
from app.models.user import User
from app.schemas.task import TaskCreate, TaskFilters, TaskListResponse, TaskRead, TaskUpdate
from app.services import project_service, task_service
from app.workers.tasks import queue_reassignment_notification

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
    task = task_service.create_task(db, project, payload)
    # Invalidate only after the commit above has succeeded -- a new task can
    # change any of the caller's cached GET /tasks variants (unfiltered,
    # every status/assignee/date-range combination, any page), so the whole
    # namespace is invalidated rather than guessing which entries changed.
    task_cache.invalidate_user_task_cache(current_user.id)
    return task


@project_tasks_router.get("", response_model=TaskListResponse)
def list_project_tasks(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    filters: TaskFilters = Depends(get_task_filters),
) -> TaskListResponse:
    # Intentionally NOT cached -- only the global GET /tasks listing is a
    # stated assignment requirement to be cache-backed. Caching this too
    # would double the surface needing invalidation for no required benefit.
    project_service.get_owned_project(db, project_id, current_user.id)
    items, total = task_service.list_tasks(db, current_user.id, filters, project_id=project_id)
    return _paginated_response(items, total, filters)


@tasks_router.get("", response_model=TaskListResponse)
def list_tasks(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    filters: TaskFilters = Depends(get_task_filters),
) -> TaskListResponse:
    cache_key, cached = task_cache.get_cached_task_list(current_user.id, filters)
    if cached is not None:
        return cached

    items, total = task_service.list_tasks(db, current_user.id, filters)
    response = _paginated_response(items, total, filters)
    task_cache.set_cached_task_list(current_user.id, cache_key, response)
    return response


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
    old_assignee_id = task.assignee_id  # captured before update_task mutates task in place
    updated = task_service.update_task(db, task, payload)

    # current_user.id is the task's project's owner_id here -- get_task_for_
    # owner already proved that. A status/assignee/due_date change (the
    # fields GET /tasks can filter/reassign on) can move this task in or out
    # of any cached filtered view or page, so the whole namespace goes stale,
    # not just one guessed entry. Reassignment doesn't need a *second*
    # user's cache invalidated: only the project owner can ever see this
    # task via GET /tasks at all (see README "Authorization"), so an
    # assignee who isn't the owner never had a cached view of it to begin
    # with.
    task_cache.invalidate_user_task_cache(current_user.id)

    # Only queue a notification for an *actual* change of assignee to a real
    # user -- not merely because "assignee_id" was present in the request
    # body (re-supplying the same value, or omitting the field entirely,
    # both leave updated.assignee_id == old_assignee_id and are no-ops
    # here), and not when the task is simply unassigned (no recipient).
    # Queued only after the DB commit above has already succeeded, per
    # README "Background jobs" -- a failure to queue never rolls back or
    # fails the request.
    new_assignee_id = updated.assignee_id
    if new_assignee_id is not None and new_assignee_id != old_assignee_id:
        queue_reassignment_notification(updated.id, new_assignee_id)

    return updated


@tasks_router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    task = task_service.get_task_for_owner(db, task_id, current_user.id)
    task_service.delete_task(db, task)
    task_cache.invalidate_user_task_cache(current_user.id)
