import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.project import Project
from app.schemas.project import ProjectCreate, ProjectUpdate


def create_project(db: Session, owner_id: uuid.UUID, data: ProjectCreate) -> Project:
    project = Project(name=data.name, description=data.description, owner_id=owner_id)
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


def list_projects_for_owner(db: Session, owner_id: uuid.UUID) -> list[Project]:
    stmt = select(Project).where(Project.owner_id == owner_id).order_by(Project.created_at)
    return list(db.scalars(stmt))


def get_owned_project(db: Session, project_id: uuid.UUID, owner_id: uuid.UUID) -> Project:
    """Fetches a project only if it exists AND belongs to owner_id.

    A project that exists but belongs to someone else raises the same 404 as
    a project that doesn't exist at all. This is a deliberate choice: a 403
    would confirm to an unauthorized caller that a given project ID is valid,
    letting them enumerate other users' project IDs. 404 reveals nothing.
    """
    stmt = select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
    project = db.scalar(stmt)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def update_project(db: Session, project: Project, data: ProjectUpdate) -> Project:
    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    return project


def delete_project(db: Session, project: Project) -> None:
    db.delete(project)
    db.commit()
