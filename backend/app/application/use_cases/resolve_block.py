"""Resolución asistida de planes bloqueados (ADR 0016).

Dos casos de uso:

- `ResolveBlock`: sobre una petición **bloqueada**, invoca al agente de seguridad
  para que proponga cómo resolverla (motivo en lenguaje de negocio + 1..3
  opciones). Impone de forma **determinista** la restricción de la categoría (a):
  una mutación de secretos NUNCA puede ofrecer `unblock_as_is`, propóngalo o no el
  modelo. Si el agente no está disponible o falla, degrada a una resolución
  determinista para que el administrador nunca se quede sin salida. Audita las
  opciones ofrecidas.
- `ApplyResolution`: ejecuta la opción que eligió el humano —desbloqueo,
  reformulación o troceo— produciendo el plan ejecutable resultante (o ninguno,
  si mantiene el bloqueo), y lo audita. No lanza el pipeline: devuelve el plan
  para que el flujo de ejecución de siempre lo arranque.

Ninguno de los dos ejecuta código ni toca repositorios: el primero solo lee y
propone; el segundo replanifica (determinista) y audita.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.core.exceptions import ConflictError, NotImplementedAdapterError
from app.core.logging import get_logger
from app.domain.entities.execution_plan import BlockCategory, ExecutionPlan, RiskLevel
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
    GovernanceAuditLog,
)
from app.domain.ports.role_agent import (
    BlockedPlanContext,
    BlockResolution,
    BlockResolver,
    ResolutionOption,
    ResolutionOptionType,
    RoleAgentError,
)
from app.domain.services import execution_rules

logger = get_logger(__name__)

NOT_BLOCKED_MESSAGE = "El plan no está bloqueado: no hay nada que resolver."
SECRET_MUTATION_CANNOT_UNBLOCK = (
    "La mutación de secretos no se desbloquea tal cual: crear, modificar, exponer "
    "o borrar credenciales no es negociable (categoría a, ADR 0016)."
)
REFORMULATION_STILL_BLOCKED = (
    "La reformulación propuesta sigue estando bloqueada por la política. Ajústala."
)
SPLIT_STILL_BLOCKED = (
    "La parte marcada como ejecutable del troceo sigue estando bloqueada. Ajústala."
)
UNBLOCK_STILL_BLOCKED = (
    "El plan sigue bloqueado tras el desbloqueo: es una mutación de secretos, que "
    "no se desbloquea jamás."
)


@dataclass(frozen=True, slots=True)
class AppliedResolution:
    """Resultado de aplicar una opción de resolución.

    `executable_plan` es el plan listo para ejecutar (desbloqueado, reformulado o
    la parte segura del troceo), o `None` si se mantuvo el bloqueo. `unblocked`
    dice si el plan nació de un desbloqueo por administrador —la ejecución tendrá
    que crearse con esa marca—. `pending_note` es lo que queda documentado como
    pendiente en un troceo, o la explicación de por qué se mantiene el bloqueo.
    """

    action: GovernanceAction
    executable_plan: ExecutionPlan | None
    unblocked: bool
    pending_note: str | None


class ResolveBlock:
    def __init__(
        self,
        planner: PlanWorkRequest,
        resolver: BlockResolver,
        audit: GovernanceAuditLog,
    ) -> None:
        self._planner = planner
        self._resolver = resolver
        self._audit = audit

    async def execute(self, request: WorkRequest, *, actor: str) -> BlockResolution:
        plan = self._planner.execute(request)
        if plan.risk is not RiskLevel.BLOCKED:
            raise ConflictError(NOT_BLOCKED_MESSAGE)

        secret = plan.block_category is BlockCategory.SECRET_MUTATION
        context = BlockedPlanContext(
            request=request,
            project=plan.project,
            classification_rule=plan.classification_rule,
            unblock_condition=plan.unblock_condition or "",
            secret_mutation=secret,
            affected_areas=plan.affected_areas,
        )
        try:
            resolution = await self._resolver.resolve_block(context)
        except (NotImplementedAdapterError, RoleAgentError) as exc:
            logger.info("resolucion_degradada", motivo=type(exc).__name__)
            resolution = _fallback_resolution(plan, secret=secret)

        # Guardián determinista de la categoría (a): pase lo que pase con el
        # modelo, una mutación de secretos no ofrece 'desbloquear tal cual'.
        resolution = _enforce_secret_mutation(resolution, secret=secret)

        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=datetime.now(UTC),
                actor=actor,
                action=GovernanceAction.RESOLUTION_OFFERED,
                description_digest=execution_rules.description_digest(request.description),
                classification_rule=plan.classification_rule,
                block_category=None if plan.block_category is None else plan.block_category.value,
                options_offered=tuple(o.type.value for o in resolution.options),
                chosen_option=None,
                outcome="offered",
            )
        )
        return resolution


class ApplyResolution:
    def __init__(self, planner: PlanWorkRequest, audit: GovernanceAuditLog) -> None:
        self._planner = planner
        self._audit = audit

    def execute(
        self,
        request: WorkRequest,
        option: ResolutionOption,
        *,
        actor: str,
        options_offered: tuple[str, ...],
    ) -> AppliedResolution:
        blocked_plan = self._planner.execute(request)
        if blocked_plan.risk is not RiskLevel.BLOCKED:
            raise ConflictError(NOT_BLOCKED_MESSAGE)
        secret = blocked_plan.block_category is BlockCategory.SECRET_MUTATION

        applied = self._apply(request, option, secret=secret)

        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=datetime.now(UTC),
                actor=actor,
                action=applied.action,
                description_digest=execution_rules.description_digest(request.description),
                classification_rule=blocked_plan.classification_rule,
                block_category=(
                    None
                    if blocked_plan.block_category is None
                    else blocked_plan.block_category.value
                ),
                options_offered=options_offered,
                chosen_option=option.type.value,
                outcome="executed" if applied.executable_plan is not None else "no_action",
            )
        )
        return applied

    def _apply(
        self, request: WorkRequest, option: ResolutionOption, *, secret: bool
    ) -> AppliedResolution:
        if option.type is ResolutionOptionType.UNBLOCK_AS_IS:
            # Categoría (a) innegociable: nunca se desbloquea una mutación de secretos.
            if secret:
                raise ConflictError(SECRET_MUTATION_CANNOT_UNBLOCK)
            plan = self._planner.execute(request, unblocked=True)
            if plan.risk is RiskLevel.BLOCKED:  # defensa en profundidad
                raise ConflictError(UNBLOCK_STILL_BLOCKED)
            return AppliedResolution(
                GovernanceAction.UNBLOCKED, plan, unblocked=True, pending_note=None
            )

        if option.type is ResolutionOptionType.REFORMULATE:
            plan = self._plan_fresh(option.reformulated_description or "", request.project_hint)
            if plan.risk is RiskLevel.BLOCKED:
                raise ConflictError(REFORMULATION_STILL_BLOCKED)
            return AppliedResolution(
                GovernanceAction.REFORMULATED, plan, unblocked=False, pending_note=None
            )

        if option.type is ResolutionOptionType.SPLIT:
            plan = self._plan_fresh(option.safe_description or "", request.project_hint)
            if plan.risk is RiskLevel.BLOCKED:
                raise ConflictError(SPLIT_STILL_BLOCKED)
            return AppliedResolution(
                GovernanceAction.SPLIT, plan, unblocked=False, pending_note=option.pending_note
            )

        # KEEP_BLOCKED: sin acción ejecutable.
        return AppliedResolution(
            GovernanceAction.KEPT_BLOCKED, None, unblocked=False, pending_note=option.implication
        )

    def _plan_fresh(self, description: str, project_hint: object) -> ExecutionPlan:
        """Planifica una descripción nueva (reformulación o parte segura) como una
        petición nueva, con su propio `work_request_id`."""
        from app.domain.entities.project_key import ProjectKey

        hint = project_hint if isinstance(project_hint, ProjectKey) else None
        request = WorkRequest(
            id=f"wr-{uuid.uuid4().hex}", description=description, project_hint=hint
        )
        return self._planner.execute(request)


# --- Guardián de la categoría (a) y resolución de reserva -------------------


def _enforce_secret_mutation(resolution: BlockResolution, *, secret: bool) -> BlockResolution:
    """Descarta cualquier `unblock_as_is` si el bloqueo es por mutación de secretos.

    Es el guardián determinista de la categoría (a): la seguridad no depende de que
    el modelo obedezca la prohibición del prompt. Si al filtrar no queda ninguna
    opción, se añade una de `keep_blocked` para no dejar la resolución vacía.
    """
    if not secret:
        return resolution
    from dataclasses import replace

    filtradas = tuple(
        o for o in resolution.options if o.type is not ResolutionOptionType.UNBLOCK_AS_IS
    )
    if not filtradas:
        filtradas = (_keep_blocked_option(),)
    return replace(resolution, options=filtradas)


def _fallback_resolution(plan: ExecutionPlan, *, secret: bool) -> BlockResolution:
    """Resolución determinista cuando el agente de seguridad no está disponible.

    Garantiza que el administrador siempre tiene al menos una salida: para un
    bloqueo frontera, desbloquear con justificación o mantener el bloqueo; para
    una mutación de secretos, solo mantener el bloqueo (no se puede reformular a
    ciegas sin el criterio del agente).
    """
    reason = (
        f"El plan quedó bloqueado. Motivo: {plan.classification_rule} "
        f"Condición para continuar: {plan.unblock_condition}"
    )
    if secret:
        return BlockResolution(business_reason=reason, options=(_keep_blocked_option(),))
    unblock = ResolutionOption(
        type=ResolutionOptionType.UNBLOCK_AS_IS,
        title="Desbloquear y ejecutar",
        implication=(
            "Un administrador confirma que la tarea es segura y la ejecuta como riesgo "
            "alto, con las medidas reforzadas. Queda registrado en auditoría."
        ),
        risk=RiskLevel.HIGH,
        justification=(
            "Desbloqueo autorizado por un administrador tras revisar que la petición "
            "no crea, modifica ni expone secretos."
        ),
    )
    return BlockResolution(business_reason=reason, options=(unblock, _keep_blocked_option()))


def _keep_blocked_option() -> ResolutionOption:
    return ResolutionOption(
        type=ResolutionOptionType.KEEP_BLOCKED,
        title="Mantener el bloqueo",
        implication=(
            "La tarea, tal y como está, no puede ejecutarse. Para hacerla viable, "
            "reescríbela para que no cree, modifique ni exponga secretos: que solo "
            "los lea del cofre como configuración."
        ),
        risk=RiskLevel.HIGH,
    )
