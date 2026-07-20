"""Claude Code Adapter: ejecución de un agente dentro de un workspace preparado.

Lo que estos endpoints **no** hacen, y no pueden hacer: aceptar un modelo, unas
herramientas, un plazo, una ruta o un `argv` del cliente; ejecutar fuera de un
workspace gestionado; ejecutar en el repositorio principal; dar `Bash` al agente;
ejecutar pruebas; hacer commit, push o Pull Requests; hablar con GitHub; lanzar
dos agentes a la vez; o tocar producción (ADR 0010).

La `description` sí se acepta —sin ella el prompt no serviría de nada— pero se
comprueba contra el digest que la ejecución guardó y contra la huella del plan.
Una descripción que no sea la que originó la ejecución no llega a construir
ningún prompt. **No se guarda, no se registra en los logs y no se devuelve.**

Lanzar un agente es de `admin`; consultar resultados, también de `operator`.
Modificar ficheros de un proyecto no es lo mismo que leer lo que pasó.

Ninguna respuesta incluye rutas absolutas, variables de entorno, el `argv`
ejecutado, el prompt, la descripción ni el diff.

**La petición se mantiene abierta hasta que el agente termina.** No hay colas ni
ejecución en segundo plano en v1, así que puede tardar hasta quince minutos.
Cualquier proxy inverso que se ponga por delante necesitará un timeout de lectura
igual o mayor que `AFA_AGENT_TIMEOUT_SECONDS`.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.api.deps import (
    get_agent_run,
    get_list_agent_runs,
    get_run_claude_agent,
    get_run_claude_agent_in_background,
)
from app.api.security import require_permission
from app.api.v1.schemas import (
    AgentRunListResponse,
    AgentRunResponse,
    RunAgentRequest,
)
from app.application.use_cases.agent_run_commands import RunClaudeAgent
from app.application.use_cases.agent_run_queries import GetAgentRun, ListAgentRuns
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(tags=["agent-runs"])


@router.post(
    "/executions/{execution_id}/agents/claude/start",
    response_model=AgentRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_claude_agent(
    execution_id: str,
    payload: RunAgentRequest,
    use_case: Annotated[RunClaudeAgent, Depends(get_run_claude_agent_in_background)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> AgentRunResponse:
    """Lanza Claude Code en segundo plano: responde en cuanto el registro nace.

    Mismas catorce comprobaciones y los mismos códigos de error que
    `POST .../agents/claude` (incluido 409 si ya hay un agente en curso), pero
    la petición no espera a que el agente termine: devuelve `202` con el
    registro en `status: "running"`, y el trabajo sigue en un hilo del servidor.
    El desenlace se consulta con `GET /agent-runs/{agent_run_id}` o con
    `GET /executions/{execution_id}/run-status`.

    - 409 adicional si el lanzamiento en segundo plano no está activado en esta
      instancia.

    Si el agente termina `succeeded` con cambios y la entrega está activada, se
    dispara la entrega automáticamente (verificar, commit, push y Pull
    Request). Un fallo de la entrega no repite el agente: se puede reintentar
    con `POST /executions/{execution_id}/delivery`.
    """
    record = use_case.start(
        execution_id=execution_id,
        agent_run_request_id=payload.agent_run_request_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return AgentRunResponse.from_entity(record)


@router.post(
    "/executions/{execution_id}/agents/claude",
    response_model=AgentRunResponse,
    status_code=status.HTTP_201_CREATED,
)
def run_claude_agent(
    execution_id: str,
    payload: RunAgentRequest,
    use_case: Annotated[RunClaudeAgent, Depends(get_run_claude_agent)],
    principal: Annotated[AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_AGENT))],
) -> AgentRunResponse:
    """Lanza Claude Code dentro del workspace de la ejecución.

    - 404 si la ejecución no existe.
    - 409 si la ejecución no está en `prepared`, si el workspace no está
      gestionado o no supera las comprobaciones de contención, si la descripción
      o la huella no coinciden con las de la ejecución, si el catálogo no declara
      un modelo de Anthropic para el rol, si ya hay un comando o un agente en
      curso, si el `agent_run_request_id` ya se usó, o si el adaptador no está
      configurado en esta instancia.
    - 422 si el proyecto no declara `modify_code` o si la descripción no cumple
      los límites de forma.

    `requested_by` sale de la credencial autenticada, no del cuerpo.
    """
    record = use_case.execute(
        execution_id=execution_id,
        agent_run_request_id=payload.agent_run_request_id,
        description=payload.description,
        project_hint=payload.project_hint,
        plan_fingerprint=payload.plan_fingerprint,
        requested_by=principal.principal_id,
    )
    return AgentRunResponse.from_entity(record)


@router.get(
    "/agent-runs",
    response_model=AgentRunListResponse,
    dependencies=[Depends(require_permission(Permission.READ_AGENT_RUNS))],
)
def list_agent_runs(
    use_case: Annotated[ListAgentRuns, Depends(get_list_agent_runs)],
) -> AgentRunListResponse:
    return AgentRunListResponse(
        agent_runs=[AgentRunResponse.from_entity(r) for r in use_case.execute()]
    )


@router.get(
    "/agent-runs/{agent_run_id}",
    response_model=AgentRunResponse,
    dependencies=[Depends(require_permission(Permission.READ_AGENT_RUNS))],
)
def get_agent_run_detail(
    agent_run_id: str,
    use_case: Annotated[GetAgentRun, Depends(get_agent_run)],
) -> AgentRunResponse:
    return AgentRunResponse.from_entity(use_case.execute(agent_run_id))
