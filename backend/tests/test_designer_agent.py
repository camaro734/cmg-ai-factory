"""Contrato del agente Diseñador (ADR 0019).

Mockup válido, HTML con <script> rechazado (con reintento y agotamiento), rondas
de iteración con feedback, y el resumen de proyecto que se le pasa al iterar.
"""

from __future__ import annotations

import pytest

from app.application.role_agents.designer_agent import MockupDesignerAgent
from app.domain.entities.agent import AgentRole
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.work_request import WorkRequest
from app.domain.ports.llm_provider import CompletionResult, LLMProvider, Message
from app.domain.ports.role_agent import HtmlMockup, RoleAgentContext, RoleAgentError

_HTML_VALIDO = (
    "<!doctype html><html><head><style>body{color:#1e2a44}</style></head>"
    "<body><h1>Pantalla</h1></body></html>"
)


class SequenceLLMProvider(LLMProvider):
    """Devuelve respuestas de una cola, una por llamada."""

    name = "sequence"

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.last_user_message = ""

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        self.calls += 1
        self.last_user_message = messages[-1].content
        content = self._responses.pop(0)
        return CompletionResult(content=content, model=model, input_tokens=0, output_tokens=0)


def _contexto() -> RoleAgentContext:
    return RoleAgentContext(
        request=WorkRequest(id="wr-1", description="Rediseña la pantalla de login"),
        project=ProjectKey.FACTORY,
    )


def _respuesta_con_html(html: str, nota: str = "Decisiones de diseño.") -> str:
    return f"{nota}\n\n```html\n{html}\n```"


async def test_un_mockup_valido_se_devuelve_tipado() -> None:
    provider = SequenceLLMProvider([_respuesta_con_html(_HTML_VALIDO)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.design(_contexto())

    assert isinstance(mockup, HtmlMockup)
    assert "<h1>Pantalla</h1>" in mockup.html
    assert mockup.notes.strip() != ""
    assert provider.calls == 1
    assert agente.role is AgentRole.DESIGNER


async def test_run_delega_en_design_sin_feedback() -> None:
    provider = SequenceLLMProvider([_respuesta_con_html(_HTML_VALIDO)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.run(_contexto())
    assert "<h1>" in mockup.html


async def test_un_html_con_script_se_reintenta_y_si_persiste_falla() -> None:
    hostil = _respuesta_con_html("<html><body><script>x()</script></body></html>")
    provider = SequenceLLMProvider([hostil, hostil])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    with pytest.raises(RoleAgentError):
        await agente.design(_contexto())
    # Reintento único: dos llamadas al modelo antes de rendirse.
    assert provider.calls == 2


async def test_un_html_con_script_en_el_primer_intento_se_recupera_en_el_reintento() -> None:
    hostil = _respuesta_con_html("<html><body><script>x()</script></body></html>")
    provider = SequenceLLMProvider([hostil, _respuesta_con_html(_HTML_VALIDO)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.design(_contexto())
    assert "<h1>Pantalla</h1>" in mockup.html
    assert provider.calls == 2


async def test_una_respuesta_sin_html_falla() -> None:
    provider = SequenceLLMProvider(["No sé diseñar esto.", "Sigo sin poder."])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    with pytest.raises(RoleAgentError):
        await agente.design(_contexto())


async def test_al_iterar_el_feedback_y_el_mockup_anterior_viajan_al_prompt() -> None:
    provider = SequenceLLMProvider([_respuesta_con_html(_HTML_VALIDO)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    await agente.design(
        _contexto(),
        feedback="Haz el botón más grande",
        previous_html="<html><body>antiguo</body></html>",
        project_briefing="Proyecto de prueba, stack web.",
    )

    prompt = provider.last_user_message
    assert "Haz el botón más grande" in prompt
    assert "antiguo" in prompt
    assert "Proyecto de prueba" in prompt
