"""Router agregado de la API v1.

TODO endpoint incluido aquí exige autenticación, porque `require_principal` se
declara en el propio router. Un endpoint nuevo nace protegido; dejarlo público
obliga a sacarlo de este router, lo que se ve en el diff.

Los permisos concretos se declaran en cada endpoint, encima de esa base.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.security import require_principal
from app.api.v1 import (
    agent_runs,
    ai_providers,
    command_runs,
    delivery,
    deploys,
    executions,
    orchestrator,
    pipeline,
    pr_review,
    project_creation,
    project_dashboard,
    projects,
    providers,
    status,
    team,
    workspaces,
)

api_v1_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_principal)],
)
api_v1_router.include_router(status.router)
# El router de creación va ANTES que el de proyectos a propósito: ambos
# cuelgan de /projects, y `/projects/{project_key}` se tragaría
# `GET /projects/new` si se registrara primero (pasó el 2026-08-07: la lista
# de proyectos nuevos respondía "No existe el proyecto solicitado").
api_v1_router.include_router(project_creation.router)
api_v1_router.include_router(projects.router)
api_v1_router.include_router(project_dashboard.router)
api_v1_router.include_router(orchestrator.router)
api_v1_router.include_router(workspaces.router)
api_v1_router.include_router(executions.router)
api_v1_router.include_router(command_runs.router)
api_v1_router.include_router(agent_runs.router)
api_v1_router.include_router(pipeline.router)
api_v1_router.include_router(delivery.router)
api_v1_router.include_router(deploys.router)
api_v1_router.include_router(pr_review.router)
api_v1_router.include_router(ai_providers.router)
api_v1_router.include_router(team.router)
api_v1_router.include_router(providers.router)
