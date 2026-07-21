"""Refinamiento de una petición: el método `refine` del CTO y su caso de uso.

Ninguna prueba sale a la red: se usa un proveedor de LLM falso. Se ejercita cada
una de las tres salidas (clara, dudas, inviable), el reintento único ante JSON
inválido y su fallo definitivo, las incoherencias que cuentan como salida no
válida, la iteración con respuestas previas, y que el caso de uso incruste el
contexto del proyecto para que las preguntas sean informadas.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.application.role_agents.cto_agent import TaskDecomposerAgent
from app.application.use_cases.refine_request import RefineRequest
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import (
    CommandName,
    ProjectCommand,
    ProjectCommandSet,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata, ProjectToolchain
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, Message
from app.domain.ports.project_catalog import ProjectCatalog
from app.domain.ports.role_agent import (
    RefinementAnswer,
    RefinementKind,
    RequestRefinement,
    RequestRefiner,
    RoleAgentContext,
    RoleAgentError,
)
from app.domain.services.project_briefing import build_project_briefing
from app.infrastructure.llm.fake_provider import FakeLLMProvider

PROMPT = "prompt de sistema de prueba"


class SequenceLLMProvider(LLMProvider):
    """Devuelve respuestas de una cola, una por llamada. Recuerda cuántas hubo."""

    name = "sequence"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.received_messages: list[list[Message]] = []

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        self.calls += 1
        self.received_messages.append(messages)
        content = self._responses.pop(0)
        return CompletionResult(content=content, model=model, input_tokens=0, output_tokens=0)


def _clear_payload(refined: str = "Añade un endpoint GET /health que devuelva 200.") -> str:
    return json.dumps({"outcome": "clear", "refined_description": refined})


def _questions_payload(*questions: dict[str, object]) -> str:
    return json.dumps({"outcome": "questions", "questions": list(questions)})


def _unfeasible_payload(reason: str = "Eso toca producción y está prohibido.") -> str:
    return json.dumps({"outcome": "unfeasible", "reason": reason})


def _contexto(descripcion: str = "haz algo con el backend", **kwargs: object) -> RoleAgentContext:
    request = WorkRequest(id="wr-1", description=descripcion)
    return RoleAgentContext(request=request, **kwargs)  # type: ignore[arg-type]


# --- El método refine del CTO -----------------------------------------------


async def test_refine_camino_claro_devuelve_reformulacion() -> None:
    provider = FakeLLMProvider(_clear_payload("Añade GET /health que devuelva {status: ok}."))
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    refinamiento = await agente.refine(_contexto())

    assert refinamiento.kind is RefinementKind.CLEAR
    assert refinamiento.refined_description == "Añade GET /health que devuelva {status: ok}."
    assert refinamiento.questions == ()
    assert refinamiento.reason is None


async def test_refine_camino_dudas_devuelve_preguntas_con_opciones() -> None:
    provider = FakeLLMProvider(
        _questions_payload(
            {"question": "¿En qué proyecto?", "options": ["factory", "erp"]},
            {"question": "¿Autenticado o público?", "options": []},
        )
    )
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    refinamiento = await agente.refine(_contexto())

    assert refinamiento.kind is RefinementKind.QUESTIONS
    assert len(refinamiento.questions) == 2
    assert refinamiento.questions[0].options == ("factory", "erp")
    assert refinamiento.questions[1].options == ()  # pregunta abierta
    assert refinamiento.refined_description is None


async def test_refine_camino_inviable_devuelve_motivo() -> None:
    provider = FakeLLMProvider(_unfeasible_payload("Fuera del alcance de la fábrica."))
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    refinamiento = await agente.refine(_contexto())

    assert refinamiento.kind is RefinementKind.UNFEASIBLE
    assert refinamiento.reason == "Fuera del alcance de la fábrica."
    assert refinamiento.questions == ()


async def test_refine_reintenta_una_vez_si_el_json_no_valida() -> None:
    provider = SequenceLLMProvider(["esto no es json", _clear_payload()])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    refinamiento = await agente.refine(_contexto())

    assert provider.calls == 2
    assert refinamiento.kind is RefinementKind.CLEAR


async def test_refine_falla_tipado_si_el_reintento_tampoco_valida() -> None:
    provider = SequenceLLMProvider(["no json", "sigue sin ser json"])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.refine(_contexto())

    assert provider.calls == 2  # no reintenta más de una vez


async def test_refine_rechaza_clara_sin_reformulacion_y_reintenta() -> None:
    # Una salida 'clear' sin refined_description es incoherente: se trata como
    # inválida y se reintenta.
    incoherente = json.dumps({"outcome": "clear"})
    provider = SequenceLLMProvider([incoherente, _clear_payload()])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    refinamiento = await agente.refine(_contexto())

    assert provider.calls == 2
    assert refinamiento.kind is RefinementKind.CLEAR


async def test_refine_rechaza_mas_de_cuatro_preguntas() -> None:
    demasiadas = _questions_payload(*({"question": f"P{i}", "options": []} for i in range(5)))
    provider = SequenceLLMProvider([demasiadas, demasiadas])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.refine(_contexto())


async def test_refine_rechaza_dudas_sin_preguntas() -> None:
    vacio = json.dumps({"outcome": "questions", "questions": []})
    provider = SequenceLLMProvider([vacio, vacio])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    with pytest.raises(RoleAgentError):
        await agente.refine(_contexto())


async def test_refine_incrusta_respuestas_previas_en_el_prompt() -> None:
    provider = SequenceLLMProvider([_clear_payload()])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    previas = (
        RefinementAnswer(question="¿En qué proyecto?", answer="factory"),
        RefinementAnswer(question="¿Autenticado?", answer="sí, con API key"),
    )
    await agente.refine(_contexto(), previous_answers=previas)

    enviado = provider.received_messages[0][-1].content
    assert "factory" in enviado
    assert "sí, con API key" in enviado
    assert "¿En qué proyecto?" in enviado


async def test_refine_incrusta_el_briefing_del_proyecto() -> None:
    provider = SequenceLLMProvider([_clear_payload()])
    agente = TaskDecomposerAgent(provider, model="claude-x", system_prompt=PROMPT)

    await agente.refine(_contexto(), project_briefing="Toolchain: pruebas pytest; linter ruff")

    enviado = provider.received_messages[0][-1].content
    assert "pytest" in enviado
    assert "ruff" in enviado


# --- El caso de uso: contexto del proyecto desde el catálogo ----------------


class _RefinerFalso(RequestRefiner):
    """Refinador que recuerda con qué contexto y briefing lo llamaron."""

    def __init__(self, resultado: RequestRefinement) -> None:
        self._resultado = resultado
        self.briefing: str | None = None
        self.previous_answers: tuple[RefinementAnswer, ...] = ()
        self.context: RoleAgentContext | None = None

    async def refine(
        self,
        context: RoleAgentContext,
        *,
        previous_answers: tuple[RefinementAnswer, ...] = (),
        project_briefing: str | None = None,
    ) -> RequestRefinement:
        self.context = context
        self.briefing = project_briefing
        self.previous_answers = previous_answers
        return self._resultado


class _CatalogoFalso(ProjectCatalog):
    def __init__(self, project: ProjectMetadata | None) -> None:
        self._project = project

    def list_all(self) -> tuple[ProjectMetadata, ...]:
        return () if self._project is None else (self._project,)

    def get(self, key: ProjectKey) -> ProjectMetadata | None:
        if self._project is not None and key == self._project.key:
            return self._project
        return None


def _proyecto_real(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectMetadata:
    """ProjectMetadata de verdad en tmp_path, con toolchain, capacidades y comandos."""
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.FACTORY,
        name="CMG AI Factory",
        local_path=tmp_path / "repo",
        workspace_path=tmp_path / "workspace",
        repository="git@github-test:owner/repo.git",
        default_branch="main",
        languages=("python", "typescript"),
        frameworks=("fastapi", "nextjs"),
        uses_docker=True,
        toolchain=ProjectToolchain(
            package_managers=("uv", "npm"),
            test_framework="pytest",
            linter="ruff",
            type_checker="mypy",
            python_version="3.12",
        ),
        commands=ProjectCommandSet(
            (
                ProjectCommand(
                    name=CommandName.TEST, argv=("uv", "run", "pytest"), workdir="backend"
                ),
                ProjectCommand(
                    name=CommandName.LINT, argv=("ruff", "check", "."), workdir="backend"
                ),
            )
        ),
        capabilities=ProjectCapabilities(
            frozenset({Capability.READ, Capability.MODIFY_CODE, Capability.RUN_TESTS})
        ),
    )


async def test_caso_de_uso_construye_el_briefing_del_proyecto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proyecto = _proyecto_real(tmp_path, monkeypatch)
    refinador = _RefinerFalso(_clear_payload_refinement())
    caso = RefineRequest(_CatalogoFalso(proyecto), refinador)

    request = WorkRequest(id="wr-1", description="algo", project_hint=ProjectKey.FACTORY)
    await caso.execute(request)

    assert refinador.briefing is not None
    assert "pytest" in refinador.briefing
    assert "ruff" in refinador.briefing
    assert "run_tests" in refinador.briefing
    # Nunca filtra rutas de la máquina ni la URL del repositorio.
    assert str(tmp_path) not in refinador.briefing
    assert "git@github-test" not in refinador.briefing


async def test_caso_de_uso_sin_proyecto_no_pasa_briefing() -> None:
    refinador = _RefinerFalso(_clear_payload_refinement())
    caso = RefineRequest(_CatalogoFalso(None), refinador)

    request = WorkRequest(id="wr-1", description="algo")  # sin project_hint
    await caso.execute(request)

    assert refinador.briefing is None


async def test_caso_de_uso_reenvia_las_respuestas_previas() -> None:
    refinador = _RefinerFalso(_clear_payload_refinement())
    caso = RefineRequest(_CatalogoFalso(None), refinador)

    previas = (RefinementAnswer(question="¿Proyecto?", answer="factory"),)
    request = WorkRequest(id="wr-1", description="algo")
    await caso.execute(request, previous_answers=previas)

    assert refinador.previous_answers == previas


# --- El servicio de briefing -------------------------------------------------


def test_briefing_incluye_stack_capacidades_y_comandos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proyecto = _proyecto_real(tmp_path, monkeypatch)

    briefing = build_project_briefing(proyecto)

    assert "CMG AI Factory" in briefing
    assert "python" in briefing and "typescript" in briefing
    assert "fastapi" in briefing
    assert "pytest" in briefing and "ruff" in briefing and "mypy" in briefing
    assert "modify_code" in briefing and "run_tests" in briefing
    assert "test" in briefing and "lint" in briefing


def _clear_payload_refinement() -> RequestRefinement:
    return RequestRefinement(
        kind=RefinementKind.CLEAR, refined_description="Descripción consolidada."
    )
