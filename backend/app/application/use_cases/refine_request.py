"""Refinamiento de una petición antes de planificarla (ADR 0013).

Paso previo y opcional al planner: el CTO analiza una petición en bruto y decide
si está lista, si necesita aclaraciones o si es inviable (ver `RequestRefinement`).
No persiste nada —el estado de la conversación vive en el cliente— y no sustituye
al planner determinista: solo afina la descripción que después viajará a él.

Aquí se resuelve el proyecto en el catálogo para darle al CTO un resumen seguro
del stack, para que sus preguntas sean informadas. Si el proveedor del CTO no
está configurado, la llamada al refinador falla ruidosamente (stub); quien invoca
este caso de uso —el endpoint— lo traduce en una degradación limpia a planificar
directo, nunca en un bloqueo.
"""

from __future__ import annotations

from app.domain.entities.work_request import WorkRequest
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.role_agent import (
    RefinementAnswer,
    RequestRefinement,
    RequestRefiner,
    RoleAgentContext,
)
from app.domain.services.project_briefing import build_project_briefing


class RefineRequest:
    """Analiza una petición con el CTO, con el contexto del proyecto elegido."""

    def __init__(self, catalog: ProjectCatalog, refiner: RequestRefiner) -> None:
        self._catalog = catalog
        self._refiner = refiner

    async def execute(
        self,
        request: WorkRequest,
        *,
        previous_answers: tuple[RefinementAnswer, ...] = (),
    ) -> RequestRefinement:
        briefing = self._project_briefing(request)
        context = RoleAgentContext(request=request, project=request.project_hint)
        return await self._refiner.refine(
            context,
            previous_answers=previous_answers,
            project_briefing=briefing,
        )

    def _project_briefing(self, request: WorkRequest) -> str | None:
        """Resumen del proyecto sugerido, o `None` si no se conoce.

        Un `project_hint` que no exista en el catálogo se trata como "sin
        proyecto": el refinamiento sigue funcionando, solo con menos contexto.
        """
        if request.project_hint is None:
            return None
        project = self._catalog.get(request.project_hint)
        if project is None:
            return None
        return build_project_briefing(project)
