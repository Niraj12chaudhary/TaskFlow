import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.task import Task
from app.models.user import User
from app.schemas.task import TaskCreate, TaskFilters, TaskUpdate


def _validate_assignee_exists(db: Session, assignee_id: uuid.UUID | None) -> None:
    if assignee_id is not None and db.get(User, assignee_id) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Assignee not found"
        )


def create_task(db: Session, project: Project, data: TaskCreate) -> Task:
    _validate_assignee_exists(db, data.assignee_id)
    task = Task(
        project_id=project.id,
        title=data.title,
        description=data.description,
        status=data.status,
        assignee_id=data.assignee_id,
        due_date=data.due_date,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def get_task_for_owner(db: Session, task_id: uuid.UUID, owner_id: uuid.UUID) -> Task:
    """Fetches a task only if it exists AND its project belongs to owner_id.

    Same 404-for-both policy as project_service.get_owned_project: a task
    that doesn't exist and a task belonging to someone else's project are
    indistinguishable to the caller, so a task UUID alone can never be used
    to probe for existence or bypass project-level authorization.
    """
    stmt = (
        select(Task)
        .join(Project, Task.project_id == Project.id)
        .where(Task.id == task_id, Project.owner_id == owner_id)
    )
    task = db.scalar(stmt)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


def update_task(db: Session, task: Task, data: TaskUpdate) -> Task:
    updates = data.model_dump(exclude_unset=True)
    if "assignee_id" in updates:
        _validate_assignee_exists(db, updates["assignee_id"])
    for field, value in updates.items():
        setattr(task, field, value)
    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: Task) -> None:
    db.delete(task)
    db.commit()


def list_tasks(
    db: Session,
    owner_id: uuid.UUID,
    filters: TaskFilters,
    project_id: uuid.UUID | None = None,
) -> tuple[list[Task], int]:
    """Backs both GET /tasks (project_id=None) and GET /projects/{id}/tasks.

    Authorization is expressed in the query itself -- the join plus
    Project.owner_id filter -- not applied to rows after fetching them, and
    it's unconditional: it's ANDed in before any of the optional filters, so
    it holds no matter which/how many filters are also supplied.
    """
    conditions = [Project.owner_id == owner_id]
    if project_id is not None:
        conditions.append(Task.project_id == project_id)
    if filters.status is not None:
        conditions.append(Task.status == filters.status)
    if filters.assignee_id is not None:
        conditions.append(Task.assignee_id == filters.assignee_id)
    if filters.due_date_from is not None:
        conditions.append(Task.due_date >= filters.due_date_from)
    if filters.due_date_to is not None:
        conditions.append(Task.due_date <= filters.due_date_to)

    base = select(Task).join(Project, Task.project_id == Project.id).where(*conditions)

    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0

    # created_at DESC with id DESC as a tiebreaker gives deterministic paging
    # even when multiple tasks share a created_at timestamp.
    items_stmt = (
        base.order_by(Task.created_at.desc(), Task.id.desc())
        .offset((filters.page - 1) * filters.page_size)
        .limit(filters.page_size)
    )
    items = list(db.scalars(items_stmt))
    return items, total
