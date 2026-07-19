"""Entrega / Pull Request: la fase posterior al agente (ADR 0011).

Este endpoint es el único punto de la plataforma que **verifica, hace commit,
push y abre un Pull Request**. Ocurre entero en el servidor: ninguna credencial
de GitHub llega al cliente ni sale en la respuesta.

Antes de tocar git, ejecuta las verificaciones que el catálogo declara para el
proyecto —los mismos comandos y las mismas garantías que el Command Runner
(ADR 0009): solo comandos ya autorizados, nunca uno libre, ni argumentos
nuevos, ni acceso a red propio—. Si alguna falla, la entrega se bloquea entera.

Lo que **no** hace, y no puede hacer: fusionar el Pull Request, hacer `push` a la
rama principal, entregar una ejecución que no esté preparada o cuyo agente no
dejara cambios, abrir el Pull Request de una ejecución de riesgo medium/high sin
aprobación humana previa, o hacer commit/push/PR si alguna verificación falla.

Entregar es de `admin`. La respuesta incluye el desenlace de cada fase y, si se
abrió, el enlace del Pull Request. Ninguna respuesta lleva rutas, stderr de git
ni el diff.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_publish_execution
from app.api.security import require_permission
from app.api.v1.schemas import DeliveryResponse
from app.application.use_cases.delivery_commands import PublishExecution
from app.domain.entities.authenticated_principal import AuthenticatedPrincipal
from app.domain.entities.role import Permission

router = APIRouter(tags=["delivery"])


@router.post(
    "/executions/{execution_id}/delivery",
    response_model=DeliveryResponse,
)
async def deliver_execution(
    execution_id: str,
    use_case: Annotated[PublishExecution, Depends(get_publish_execution)],
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_permission(Permission.RUN_DELIVERY))
    ],
) -> DeliveryResponse:
    """Verifica, genera el commit, sube la rama y abre el Pull Request.

    - 404 si la ejecución no existe.
    - 409 si la ejecución no está en `prepared`, si su workspace no está
      gestionado o no supera las comprobaciones de contención, si no hay una
      ejecución de agente que terminara bien y dejara cambios, si el riesgo exige
      aprobación humana que aún no consta, si la rama coincide con la principal, o
      si la entrega no está activada en esta instancia.
    - 200 con `status: "failed"` si alguna fase falla, incluida la verificación:
      la petición se procesó, pero la entrega no se completó. Si falla la
      verificación, no se hace commit, ni push, ni se abre ningún Pull Request.

    `requested_by` sale de la credencial autenticada, no del cuerpo.
    """
    delivery = await use_case.execute(execution_id, requested_by=principal.principal_id)
    return DeliveryResponse.from_entity(delivery)
