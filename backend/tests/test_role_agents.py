"""Pruebas de los tres agentes de rol sobre LLM, con un proveedor falso.

Ninguna sale a la red. Se ejercita cada rol en su camino feliz, el reintento del
CTO ante JSON inválido (y su fallo definitivo), el veto de seguridad con cada
tipo de hallazgo y su fallo cerrado, y la redacción que aplican seguridad y
revisor antes de que un diff llegue al modelo o un informe llegue a `reports/`.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from structlog.testing import capture_logs

from app.application.role_agents.cto_agent import TaskDecomposerAgent
from app.application.role_agents.reviewer_agent import ReportWriterAgent
from app.application.role_agents.security_agent import SecurityReviewerAgent
from app.domain.entities.execution_plan import RiskLevel
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.llm_provider import (
    CompletionResult,
    LLMProvider,
    LLMProviderError,
    Message,
)
from app.domain.ports.role_agent import (
    RoleAgentContext,
    RoleAgentError,
    SecurityDecision,
    SecurityFindingKind,
    TaskType,
)
from app.infrastructure.llm.fake_provider import FakeLLMProvider

PROMPT = "prompt de sistema de prueba"


class SequenceLLMProvider(LLMProvider):
    """Devuelve respuestas de una cola, una por llamada. Recuerda cuántas hubo."""

    name = "sequence"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        self.calls += 1
        content = self._responses.pop(0)
        return CompletionResult(content=content, model=model, input_tokens=0, output_tokens=0)


class FailingLLMProvider(LLMProvider):
    """Simula un proveedor caído: `complete` siempre lanza `LLMProviderError`."""

    name = "failing"

    def __init__(self, message: str) -> None:
        self._message = message

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        raise LLMProviderError(self._message)


def _cto_payload(*tasks: dict[str, str]) -> str:
    return json.dumps({"tasks": list(tasks)})


def _tarea(**overrides: str) -> dict[str, str]:
    base = {
        "project": "factory",
        "type": "feature",
        "estimated_risk": "low",
        "description": "Añadir un endpoint de salud al backend.",
    }
    base.update(overrides)
    return base


def _contexto(**kwargs: object) -> RoleAgentContext:
    request = WorkRequest(id="wr-1", description="haz algo con el backend")
    return RoleAgentContext(request=request, **kwargs)  # type: ignore[arg-type]


# --- CTO --------------------------------------------------------------------


async def test_cto_camino_feliz_descompone_en_tareas() -> None:
    provider = FakeLLMProvider(
        _cto_payload(_tarea(), _tarea(type="docs", description="Documenta."))
    )
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    breakdown = await agente.run(_contexto())

    assert len(breakdown.tasks) == 2
    assert breakdown.tasks[0].project is ProjectKey.FACTORY
    assert breakdown.tasks[0].type is TaskType.FEATURE
    assert breakdown.tasks[0].estimated_risk is RiskLevel.LOW
    assert breakdown.tasks[1].type is TaskType.DOCS


async def test_cto_reintenta_una_vez_si_el_json_no_valida() -> None:
    provider = SequenceLLMProvider(["esto no es json", _cto_payload(_tarea())])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    breakdown = await agente.run(_contexto())

    assert provider.calls == 2  # un intento y un único reintento
    assert len(breakdown.tasks) == 1


async def test_cto_falla_tipado_si_el_reintento_tampoco_valida() -> None:
    provider = SequenceLLMProvider(["no json", "sigue sin ser json"])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto())

    assert provider.calls == 2  # no reintenta más de una vez


async def test_cto_rechaza_riesgo_blocked_y_reintenta() -> None:
    # 'blocked' no lo puede estimar el CTO: se trata como salida inválida.
    provider = SequenceLLMProvider(
        [_cto_payload(_tarea(estimated_risk="blocked")), _cto_payload(_tarea())]
    )
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    breakdown = await agente.run(_contexto())

    assert provider.calls == 2
    assert breakdown.tasks[0].estimated_risk is RiskLevel.LOW


async def test_cto_rechaza_lista_de_tareas_vacia() -> None:
    provider = SequenceLLMProvider([json.dumps({"tasks": []}), json.dumps({"tasks": []})])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto())


# --- Seguridad --------------------------------------------------------------


def _verdict_payload(decision: str, *findings: dict[str, str]) -> str:
    return json.dumps({"decision": decision, "findings": list(findings)})


async def test_seguridad_aprueba_sin_hallazgos() -> None:
    provider = FakeLLMProvider(_verdict_payload("approve"))
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    verdict = await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff inofensivo"))

    assert verdict.decision is SecurityDecision.APPROVE
    assert not verdict.blocks_delivery
    assert verdict.findings == ()


@pytest.mark.parametrize("kind", list(SecurityFindingKind))
async def test_seguridad_veta_con_cada_tipo_de_hallazgo(kind: SecurityFindingKind) -> None:
    payload = _verdict_payload(
        "veto", {"kind": kind.value, "detail": "riesgo detectado en el diff"}
    )
    provider = FakeLLMProvider(payload)
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    verdict = await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff peligroso"))

    assert verdict.decision is SecurityDecision.VETO
    assert verdict.blocks_delivery  # un veto es vinculante
    assert verdict.findings[0].kind is kind


async def test_seguridad_falla_cerrado_ante_respuesta_ilegible() -> None:
    provider = FakeLLMProvider("no soy json")
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))


async def test_seguridad_traduce_el_fallo_del_proveedor_sin_perder_el_motivo() -> None:
    # El episodio de gpt-5.6: la llamada HTTP muere antes de que haya veredicto.
    # Un `LLMProviderError` suelto no lo captura nadie aguas arriba y el
    # pipeline lo etiquetaba como fallo de entrega; envuelto en
    # `RoleAgentError`, la fase de seguridad lo persiste con su motivo.
    motivo = "La API de OpenAI respondió HTTP 400: Unsupported parameter: 'max_tokens'."
    provider = FailingLLMProvider(motivo)
    agente = SecurityReviewerAgent(provider, model="gpt-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError) as exc:
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))

    assert "proveedor" in str(exc.value)
    assert motivo in str(exc.value)  # el motivo del proveedor viaja intacto


async def test_seguridad_no_acepta_un_veto_sin_hallazgos() -> None:
    # Fallo cerrado: un veto sin justificar es incoherente, no un visto bueno.
    provider = FakeLLMProvider(_verdict_payload("veto"))
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))


@pytest.mark.parametrize(
    "envolver",
    [
        pytest.param(lambda payload: f"```json\n{payload}\n```", id="fence_con_lenguaje"),
        pytest.param(lambda payload: f"```\n{payload}\n```", id="fence_sin_lenguaje"),
        pytest.param(lambda payload: f"Aquí tienes el veredicto:\n{payload}", id="prosa_antes"),
        pytest.param(lambda payload: f"{payload}\n¿Necesitas algo más?", id="prosa_despues"),
        pytest.param(
            lambda payload: f"Veredicto:\n```json\n{payload}\n```\nFin.",
            id="fence_con_prosa_a_ambos_lados",
        ),
    ],
)
async def test_seguridad_tolera_envoltorio_alrededor_del_json(
    envolver: Callable[[str], str],
) -> None:
    payload = _verdict_payload("approve")
    provider = FakeLLMProvider(envolver(payload))
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    verdict = await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff inofensivo"))

    assert verdict.decision is SecurityDecision.APPROVE


async def test_seguridad_sigue_fallando_cerrado_con_json_genuinamente_invalido() -> None:
    # Ni fences ni extracción deben inventar un objeto donde no lo hay.
    provider = FakeLLMProvider("esto no es json en absoluto, ni con llaves")
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))


async def test_seguridad_sigue_fallando_cerrado_con_schema_invalido_bajo_fence() -> None:
    # El objeto se extrae del fence, pero el schema (veto sin hallazgos) sigue
    # siendo inválido: la tolerancia de extracción no relaja la validación.
    payload = _verdict_payload("veto")
    provider = FakeLLMProvider(f"```json\n{payload}\n```")
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))


async def test_seguridad_registra_extracto_acotado_del_contenido_ilegible() -> None:
    contenido = "prosa sin json " * 60  # bien por encima de 500 caracteres
    provider = FakeLLMProvider(contenido)
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with capture_logs() as logs, pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))

    (entrada,) = [e for e in logs if e["event"] == "seguridad_veredicto_no_legible"]
    assert entrada["contenido"] == contenido[:500]  # nunca el contenido completo
    assert len(entrada["contenido"]) == 500


async def test_seguridad_redacta_el_contenido_registrado_si_trae_un_secreto() -> None:
    contenido = "no es json: API_KEY=sk-supersecretvalue1234567890"
    provider = FakeLLMProvider(contenido)
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with capture_logs() as logs, pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))

    (entrada,) = [e for e in logs if e["event"] == "seguridad_veredicto_no_legible"]
    assert "sk-supersecretvalue1234567890" not in entrada["contenido"]
    assert "<redactado>" in entrada["contenido"]


async def test_cto_tolera_json_envuelto_en_fence_de_markdown() -> None:
    payload = f"```json\n{_cto_payload(_tarea())}\n```"
    provider = FakeLLMProvider(payload)
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    breakdown = await agente.run(_contexto())

    assert len(breakdown.tasks) == 1


async def test_seguridad_redacta_el_diff_antes_de_enviarlo_al_modelo() -> None:
    provider = FakeLLMProvider(_verdict_payload("approve"))
    agente = SecurityReviewerAgent(provider, model="claude-x", system_prompt=PROMPT)

    diff = "def f():\n    API_KEY=sk-supersecretvalue1234567890\n"
    await agente.run(_contexto(project=ProjectKey.FACTORY, diff=diff))

    enviado = provider.received_messages[0][-1].content
    assert "sk-supersecretvalue1234567890" not in enviado
    assert "<redactado>" in enviado


# --- Revisor ----------------------------------------------------------------


async def test_revisor_camino_feliz_devuelve_markdown() -> None:
    informe = "## Resumen\n\nCambio sencillo y seguro.\n"
    provider = FakeLLMProvider(informe)
    agente = ReportWriterAgent(provider, model="claude-x", system_prompt=PROMPT)

    report = await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff"))

    assert "## Resumen" in report.markdown


async def test_revisor_redacta_secretos_del_informe() -> None:
    informe = "## Resumen\n\nVi esta clave: token=ghp_abcdefghijklmnopqrstuvwxyz012345\n"
    provider = FakeLLMProvider(informe)
    agente = ReportWriterAgent(provider, model="claude-x", system_prompt=PROMPT)

    report = await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff"))

    assert "ghp_abcdefghijklmnopqrstuvwxyz012345" not in report.markdown
    assert "<redactado>" in report.markdown


async def test_revisor_rechaza_un_informe_vacio() -> None:
    provider = FakeLLMProvider("   \n  ")
    agente = ReportWriterAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="diff"))


async def test_el_revisor_traduce_el_fallo_del_proveedor_sin_perder_el_motivo() -> None:
    """El episodio de Gemini (2026-08-06): la API murió en la fase del revisor
    tras un pipeline entero en verde, y el fallo salió como "inesperado". El
    mismo contrato que seguridad: envuelto en RoleAgentError, con el motivo."""
    motivo = "No se ha podido hablar con la API de Google Gemini."
    provider = FailingLLMProvider(motivo)
    agente = ReportWriterAgent(provider, model="gemini-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError) as exc:
        await agente.run(_contexto(project=ProjectKey.FACTORY, diff="x"))

    assert "proveedor" in str(exc.value)
    assert motivo in str(exc.value)


async def test_el_cto_traduce_el_fallo_del_proveedor_sin_perder_el_motivo() -> None:
    motivo = "No se ha podido hablar con la API de Google Gemini."
    provider = FailingLLMProvider(motivo)
    agente = TaskDecomposerAgent(provider, model="gemini-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError) as exc:
        await agente.run(_contexto(project=ProjectKey.FACTORY))

    assert "proveedor" in str(exc.value)
    assert motivo in str(exc.value)
