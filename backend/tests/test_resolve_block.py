"""Resolución asistida de planes bloqueados: casos de uso (ADR 0016).

Sin red ni LLM: el `BlockResolver` se sustituye por un doble. El planner y el
audit log son reales (JSON en `tmp_path`). Se comprueba: cada tipo de opción, la
restricción de la categoría (a), la ejecución de la opción elegida, la degradación
cuando el agente no está disponible, y la auditoría completa.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.application.use_cases.plan_work_request import PlanWorkRequest
from app.application.use_cases.resolve_block import ApplyResolution, ResolveBlock
from app.core.exceptions import ConflictError, NotImplementedAdapterError
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.governance_audit_log import GovernanceAction
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.role_agent import (
    BlockedPlanContext,
    BlockResolution,
    BlockResolver,
    ResolutionOption,
    ResolutionOptionType,
    RoleAgentError,
)
from app.infrastructure.state.json_governance_audit_log import JsonGovernanceAuditLog

MUTACION = "Modifica las credenciales de Factusol"
FRONTERA = "Sincronizar Factusol con el ERP"


class CatalogoVacio(ProjectCatalog):
    """Devuelve None para cualquier proyecto: un bloqueo sigue bloqueado igual."""

    def get(self, key: ProjectKey) -> None:
        return None

    def list_all(self) -> tuple[object, ...]:  # type: ignore[override]
        return ()


class ResolverFalso(BlockResolver):
    def __init__(self, resolution: BlockResolution | None = None, falla: bool = False) -> None:
        self.contexto: BlockedPlanContext | None = None
        self._resolution = resolution
        self._falla = falla

    async def resolve_block(self, context: BlockedPlanContext) -> BlockResolution:
        self.contexto = context
        if self._falla:
            raise RoleAgentError("proveedor no disponible")
        assert self._resolution is not None
        return self._resolution


def _unblock_option() -> ResolutionOption:
    return ResolutionOption(
        type=ResolutionOptionType.UNBLOCK_AS_IS,
        title="Desbloquear",
        implication="Se ejecuta como riesgo alto.",
        risk=RiskLevel.HIGH,
        justification="El admin confirma que es seguro.",
    )


def _reformulate_option(desc: str) -> ResolutionOption:
    return ResolutionOption(
        type=ResolutionOptionType.REFORMULATE,
        title="Reformular",
        implication="Mismo objetivo sin pisar la política.",
        risk=RiskLevel.MEDIUM,
        reformulated_description=desc,
    )


def _split_option(safe: str, pending: str) -> ResolutionOption:
    return ResolutionOption(
        type=ResolutionOptionType.SPLIT,
        title="Trocear",
        implication="Parte segura ahora, resto pendiente.",
        risk=RiskLevel.MEDIUM,
        safe_description=safe,
        pending_note=pending,
    )


def _keep_option() -> ResolutionOption:
    return ResolutionOption(
        type=ResolutionOptionType.KEEP_BLOCKED,
        title="Mantener",
        implication="No es viable tal cual.",
        risk=RiskLevel.HIGH,
    )


@pytest.fixture
def audit(tmp_path: Path) -> JsonGovernanceAuditLog:
    return JsonGovernanceAuditLog(tmp_path / "governance")


@pytest.fixture
def planner() -> PlanWorkRequest:
    return PlanWorkRequest(CatalogoVacio())


def _request(description: str) -> WorkRequest:
    return WorkRequest(id="wr-1", description=description, project_hint=ProjectKey.ERP)


# --- ResolveBlock -----------------------------------------------------------


async def test_resolver_una_peticion_no_bloqueada_es_conflicto(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ResolveBlock(planner, ResolverFalso(BlockResolution("x", (_keep_option(),))), audit)
    with pytest.raises(ConflictError):
        await use_case.execute(_request("Corregir una errata"), actor="admin")


async def test_resolucion_de_frontera_conserva_todas_las_opciones(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    resolution = BlockResolution("motivo", (_unblock_option(), _keep_option()))
    use_case = ResolveBlock(planner, ResolverFalso(resolution), audit)

    result = await use_case.execute(_request(FRONTERA), actor="admin")

    tipos = {o.type for o in result.options}
    assert ResolutionOptionType.UNBLOCK_AS_IS in tipos
    # Auditado como opciones ofrecidas.
    entradas = audit.list_all()
    assert len(entradas) == 1
    assert entradas[0].action is GovernanceAction.RESOLUTION_OFFERED
    assert "unblock_as_is" in entradas[0].options_offered


async def test_mutacion_de_secretos_nunca_ofrece_desbloqueo_tal_cual(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    """Aunque el modelo lo proponga, el dominio descarta 'unblock_as_is' en (a)."""
    resolution = BlockResolution("motivo", (_unblock_option(), _keep_option()))
    use_case = ResolveBlock(planner, ResolverFalso(resolution), audit)

    result = await use_case.execute(_request(MUTACION), actor="admin")

    tipos = {o.type for o in result.options}
    assert ResolutionOptionType.UNBLOCK_AS_IS not in tipos
    assert result.options  # al menos una opción sigue quedando


async def test_agente_no_disponible_degrada_a_resolucion_determinista(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ResolveBlock(planner, ResolverFalso(falla=True), audit)

    result = await use_case.execute(_request(FRONTERA), actor="admin")

    assert result.options  # el admin nunca se queda sin salida
    assert audit.list_all()  # y queda auditado igual


async def test_agente_no_disponible_en_mutacion_solo_da_mantener_bloqueo(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    class ResolverStub(BlockResolver):
        async def resolve_block(self, context: BlockedPlanContext) -> BlockResolution:
            raise NotImplementedAdapterError("sin proveedor")

    use_case = ResolveBlock(planner, ResolverStub(), audit)

    result = await use_case.execute(_request(MUTACION), actor="admin")

    assert all(o.type is not ResolutionOptionType.UNBLOCK_AS_IS for o in result.options)


# --- ApplyResolution --------------------------------------------------------


def test_aplicar_desbloqueo_de_frontera_produce_plan_ejecutable(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)

    applied = use_case.execute(
        _request(FRONTERA),
        _unblock_option(),
        actor="admin",
        options_offered=("unblock_as_is", "keep_blocked"),
    )

    assert applied.action is GovernanceAction.UNBLOCKED
    assert applied.unblocked is True
    assert applied.executable_plan is not None
    assert applied.executable_plan.risk is RiskLevel.HIGH
    assert audit.list_all()[0].chosen_option == "unblock_as_is"


def test_aplicar_desbloqueo_a_una_mutacion_de_secretos_se_rechaza(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)
    with pytest.raises(ConflictError):
        use_case.execute(
            _request(MUTACION), _unblock_option(), actor="admin", options_offered=("unblock_as_is",)
        )


def test_aplicar_reformulacion_replanifica_la_nueva_descripcion(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)

    applied = use_case.execute(
        _request(MUTACION),
        _reformulate_option("Lee las credenciales del cofre como configuración"),
        actor="admin",
        options_offered=("reformulate", "keep_blocked"),
    )

    assert applied.action is GovernanceAction.REFORMULATED
    assert applied.executable_plan is not None
    assert applied.executable_plan.risk is not RiskLevel.BLOCKED
    assert applied.unblocked is False


def test_aplicar_reformulacion_que_sigue_bloqueada_es_conflicto(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)
    with pytest.raises(ConflictError):
        use_case.execute(
            _request(MUTACION),
            _reformulate_option("Rota las credenciales de Factusol"),  # sigue siendo mutación
            actor="admin",
            options_offered=("reformulate",),
        )


def test_aplicar_troceo_planifica_la_parte_segura_y_documenta_lo_pendiente(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)

    applied = use_case.execute(
        _request(MUTACION),
        _split_option(
            "Documenta cómo se leen las credenciales del cofre",
            "Rotar las credenciales lo hará una persona a mano",
        ),
        actor="admin",
        options_offered=("split", "keep_blocked"),
    )

    assert applied.action is GovernanceAction.SPLIT
    assert applied.executable_plan is not None
    assert applied.pending_note == "Rotar las credenciales lo hará una persona a mano"


def test_aplicar_mantener_bloqueo_no_produce_plan(
    planner: PlanWorkRequest, audit: JsonGovernanceAuditLog
) -> None:
    use_case = ApplyResolution(planner, audit)

    applied = use_case.execute(
        _request(MUTACION), _keep_option(), actor="admin", options_offered=("keep_blocked",)
    )

    assert applied.action is GovernanceAction.KEPT_BLOCKED
    assert applied.executable_plan is None
    assert audit.list_all()[0].outcome == "no_action"
