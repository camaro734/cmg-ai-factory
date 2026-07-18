"""Dependencias de FastAPI.

Los objetos se construyen una vez al crear la aplicación y se guardan en
app.state; aquí solo se recuperan. Así los routers dependen de puertos, no de
adaptadores.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.application.use_cases.project_queries import (
    GetProject,
    GetProjectCommands,
    GetRepositoryStatus,
    ListProjects,
)
from app.core.config import Settings
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.repository_inspector import RepositoryInspector


def get_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_project_catalog(request: Request) -> ProjectCatalog:
    return request.app.state.project_catalog  # type: ignore[no-any-return]


def get_repository_inspector(request: Request) -> RepositoryInspector:
    return request.app.state.repository_inspector  # type: ignore[no-any-return]


def get_list_projects(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> ListProjects:
    return ListProjects(catalog)


def get_project(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> GetProject:
    return GetProject(catalog)


def get_repository_status(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
    inspector: Annotated[RepositoryInspector, Depends(get_repository_inspector)],
) -> GetRepositoryStatus:
    return GetRepositoryStatus(catalog, inspector)


def get_project_commands(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> GetProjectCommands:
    return GetProjectCommands(catalog)


def get_plan_work_request(
    catalog: Annotated[ProjectCatalog, Depends(get_project_catalog)],
) -> PlanWorkRequest:
    return PlanWorkRequest(catalog)
