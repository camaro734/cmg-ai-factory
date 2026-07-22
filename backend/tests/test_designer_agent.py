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
        self.last_max_tokens = 0

    async def complete(
        self, messages: list[Message], *, model: str, max_tokens: int = 4096
    ) -> CompletionResult:
        self.calls += 1
        self.last_user_message = messages[-1].content
        self.last_max_tokens = max_tokens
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


_HTML_COMPLETO = (
    "<!doctype html>\n<html lang='es'><head><meta charset='utf-8'>"
    "<style>body{color:#1e2a44;background:#f6f4ef}</style></head>"
    "<body><h1>Ejecuciones recientes</h1></body></html>"
)


async def test_html_con_fences_y_nota_antes_se_parsea_limpio() -> None:
    """Caso real del estreno (ejecución de3a1ddd…): el modelo devolvió el HTML
    envuelto en un fence ```html con la nota delante. El parseo debe quitar el
    fence y la prosa, y NO dejar el marcador pegado a la nota."""
    respuesta = (
        "El mockup usa una tarjeta blanca sobre fondo hundido y comunica la "
        "clicabilidad sin JavaScript.\n\n```html\n" + _HTML_COMPLETO + "\n```\n"
        "Espero que encaje con la marca."
    )
    provider = SequenceLLMProvider([respuesta])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.design(_contexto())

    assert "```" not in mockup.html  # el fence no viaja dentro del HTML
    assert mockup.html.rstrip().endswith("</html>")  # se recorta a su cierre
    assert "```" not in mockup.notes  # ni pegado a la nota
    assert not mockup.notes.rstrip().endswith("html")  # el síntoma reportado
    assert provider.calls == 1


async def test_html_con_fence_sin_cerrar_no_deja_marcador_en_la_nota() -> None:
    """Respuesta recortada: el fence ```html abre pero no cierra (como en el
    incidente). La nota no debe quedarse con el marcador ```html."""
    respuesta = "Nota de diseño de la pantalla.\n\n```html\n" + _HTML_COMPLETO
    provider = SequenceLLMProvider([respuesta])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.design(_contexto())

    assert "```" not in mockup.notes
    assert mockup.notes.strip() == "Nota de diseño de la pantalla."
    assert "<h1>Ejecuciones recientes</h1>" in mockup.html


async def test_html_genuinamente_invalido_con_fences_sigue_fallando() -> None:
    """Un HTML con `<script>` dentro del fence sigue rechazándose: la tolerancia
    al fence no relaja la validación de seguridad."""
    hostil = "Nota.\n\n```html\n<!doctype html><html><body><script>x()</script></body></html>\n```"
    provider = SequenceLLMProvider([hostil, hostil])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    with pytest.raises(RoleAgentError):
        await agente.design(_contexto())


async def test_el_disenador_pide_suficientes_tokens_para_un_mockup_completo() -> None:
    """Con el 4096 por defecto el HTML se recortaba y se veía en blanco: el
    diseñador debe pedir un tope de tokens holgado."""
    provider = SequenceLLMProvider([_respuesta_con_html(_HTML_VALIDO)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    await agente.design(_contexto())

    # Muy por encima del 4096 por defecto que truncaba el mockup.
    assert provider.last_max_tokens >= 8_192


async def test_un_mockup_con_svg_en_linea_es_valido() -> None:
    """Reproduce el estreno fallido (rama ai/task/830a75c8…): el modelo devuelve un
    mockup autocontenido con un icono SVG EN LÍNEA cuyo `xmlns` es una URL http.

    Antes, el validador lo tomaba por "recurso externo" y el diseñador se rendía
    tras el reintento. Un namespace XML no descarga nada: debe aceptarse a la
    primera, sin reintento.
    """
    html_con_svg = (
        "<!doctype html><html lang='es'><head><style>body{color:#1e2a44}</style></head>"
        "<body><h1>Entrar</h1>"
        "<svg width='22' height='22' viewBox='0 0 22 22' fill='none' "
        "xmlns='http://www.w3.org/2000/svg' aria-hidden='true'>"
        "<path d='M1 1h20v20H1z' fill='#5ec9b7'/></svg>"
        "<a href='#'>¿Olvidaste tu contraseña?</a></body></html>"
    )
    provider = SequenceLLMProvider([_respuesta_con_html(html_con_svg)])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    mockup = await agente.design(_contexto())

    assert "www.w3.org/2000/svg" in mockup.html
    assert provider.calls == 1  # aceptado a la primera, sin reintento


async def test_un_html_con_script_se_reintenta_y_si_persiste_falla() -> None:
    hostil = _respuesta_con_html("<html><body><script>x()</script></body></html>")
    provider = SequenceLLMProvider([hostil, hostil])
    agente = MockupDesignerAgent(provider, model="m", system_prompt="sys")

    with pytest.raises(RoleAgentError) as exc:
        await agente.design(_contexto())
    # Reintento único: dos llamadas al modelo antes de rendirse.
    assert provider.calls == 2
    # El motivo fino viaja en el error, para que la fase lo persista (no un
    # mensaje genérico): aquí, el rechazo del <script>.
    assert "script" in str(exc.value).lower()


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
