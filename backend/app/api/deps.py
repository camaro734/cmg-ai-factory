"""Dependencias de FastAPI.

Los objetos se construyen una vez durante el arranque y se guardan en app.state;
aquí solo se recuperan. Así los routers dependen de puertos, no de adaptadores.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.application.use_cases.list_projects import ListProjects
from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.config import Settings
from app.domain.ports.repositories import ProjectRepository


def get_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_project_repository(request: Request) -> ProjectRepository:
    return request.app.state.project_repository  # type: ignore[no-any-return]


def get_list_projects(
    repository: Annotated[ProjectRepository, Depends(get_project_repository)],
) -> ListProjects:
    return ListProjects(repository)


def get_plan_work_request(
    repository: Annotated[ProjectRepository, Depends(get_project_repository)],
) -> PlanWorkRequest:
    return PlanWorkRequest(repository)
