"""Command Runner: ejecución de comandos declarados en el catálogo.

Lo que estos endpoints **no** hacen, y no pueden hacer: aceptar un comando libre,
aceptar una cadena de shell, aceptar argumentos o un directorio del cliente,
ejecutar fuera de un workspace gestionado, ejecutar en el repositorio principal,
ejecutar `compose_config`, llamar a Claude Code o a cualquier LLM, modificar
ficheros por cuenta de un agente, hacer commit, push o Pull Requests, hablar con
GitHub o tocar producción (ADR 0009).

El comando se elige por **nombre**, y ese nombre pertenece a un conjunto cerrado
(`CommandName`). El `argv`, el directorio de trabajo y el plazo salen del
catálogo y del dominio, nunca de la petición.

Lanzar un comando es de `admin`; consultar resultados, también de `operator`.
Ejecutar código de un proyecto no es lo mismo que leer lo que pasó.

Ninguna respuesta incluye rutas absolutas, variables de entorno, el `argv`
ejecutado ni la salida completa del proceso.

**La petición se mantiene abierta hasta que el comando termina.** No hay colas ni
ejecución en segundo plano en v1, así que un `test` puede tardar hasta cinco
minutos en responder.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import get_command_run, get_list_command_runs, get_run_command
from app.api.security import require_permission
from app.api.v1.schemas import (
    CommandRunListResponse,
    CommandRunResponse,
    RunCommandRequest,
)
from app.application.use_cases.command_run_commands import RunCommand
from app.application.use_cases.command_run_queries import GetCommandRun, ListCommandRuns
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(tags=["command-runs"])


@router.post(
    "/executions/{execution_id}/commands/{command_name}",
    response_model=CommandRunResponse,
    status_code=status.HTTP_201_CREATED,
)
def run_command(
    execution_id: str,
    command_name: str,
    payload: RunCommandRequest,
    use_case: Annotated[RunCommand, Depends(get_run_command)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_COMMAND))
    ],
) -> CommandRunResponse:
    """Ejecuta un comando del catálogo dentro del workspace de la ejecución.

    - 404 si la ejecución no existe o el proyecto no declara ese comando.
    - 409 si la ejecución no está en `prepared`, si el comando está bloqueado en
      esta versión, si ya hay otro comando en curso para esa ejecución, si el
      `run_request_id` ya se usó, o si el workspace no supera las comprobaciones
      de contención.
    - 422 si el proyecto no declara la capacidad que el comando exige.

    `requested_by` sale de la credencial autenticada, no del cuerpo.
    """
    record = use_case.execute(
        execution_id=execution_id,
        command_name=command_name,
        run_request_id=payload.run_request_id,
        requested_by=principal.principal_id,
    )
    return CommandRunResponse.from_entity(record)


@router.get(
    "/command-runs",
    response_model=CommandRunListResponse,
    dependencies=[Depends(require_permission(Permission.READ_COMMAND_RUNS))],
)
def list_command_runs(
    use_case: Annotated[ListCommandRuns, Depends(get_list_command_runs)],
) -> CommandRunListResponse:
    return CommandRunListResponse(
        command_runs=[CommandRunResponse.from_entity(r) for r in use_case.execute()]
    )


@router.get(
    "/command-runs/{run_id}",
    response_model=CommandRunResponse,
    dependencies=[Depends(require_permission(Permission.READ_COMMAND_RUNS))],
)
def get_command_run_detail(
    run_id: str,
    use_case: Annotated[GetCommandRun, Depends(get_command_run)],
) -> CommandRunResponse:
    return CommandRunResponse.from_entity(use_case.execute(run_id))
