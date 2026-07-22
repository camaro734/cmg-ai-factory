"""Catálogo de agentes respaldado por `agents/<rol>/agent.yaml`.

Lee cada `agent.yaml`, lo **valida ruidosamente** (rol, proveedor, modelo,
capacidades, restricciones y modo de ejecución) y, para los roles que ejecutan
sobre LLM, carga su prompt de sistema desde `agents/<rol>/prompt.md`. Un yaml
inválido o un prompt que falte impiden construir el catálogo: se falla al
arrancar, no en la primera petición (mismo criterio que `YamlProjectCatalog`).

Dos modos de ejecución, declarados en el propio yaml:

- `llm_provider` — el agente habla con un `LLMProvider` (CTO, seguridad, revisor).
  Se construye con el `ProviderResolver` y exige un `prompt.md`.
- `claude_code_adapter` — el agente **escribe código** y su ejecución real es el
  Claude Code Adapter, no un `LLMProvider` (developer, qa). Aquí su entrada es
  puramente declarativa-informativa: no se resuelve proveedor ni se carga
  prompt, porque el prompt de ese agente lo **compone el servidor** con datos ya
  verificados (`domain/services/agent_prompt`, ADR 0010), no un fichero suelto.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from app.core.exceptions import ConfigurationError
from app.domain.entities.agent import Agent, AgentRole

_ALLOWED_KEYS = frozenset(
    {
        "name",
        "role",
        "description",
        "provider",
        "model",
        "execution",
        "capabilities",
        "restrictions",
    }
)

#: Proveedores que el resolver sabe cablear. Un yaml que declare otro se rechaza
#: al cargar, no al invocar.
KNOWN_PROVIDERS = frozenset({"openai", "anthropic", "gemini", "kimi"})


class AgentExecution(StrEnum):
    """Cómo se ejecuta de verdad un agente."""

    LLM_PROVIDER = "llm_provider"
    CLAUDE_CODE_ADAPTER = "claude_code_adapter"


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Un agente cargado desde su yaml, ya validado.

    `agent` es la entidad del dominio (nombre, rol, proveedor, modelo,
    capacidades). `prompt` es el texto de `prompt.md` para los agentes
    `llm_provider`, y `None` para los `claude_code_adapter`, que no tienen uno.
    """

    agent: Agent
    execution: AgentExecution
    restrictions: tuple[str, ...]
    prompt: str | None


class YamlAgentCatalog:
    """Todos los agentes declarados bajo un directorio `agents/`."""

    def __init__(self, agents_dir: Path) -> None:
        self._by_role = _load(agents_dir)

    def definitions(self) -> tuple[AgentDefinition, ...]:
        return tuple(self._by_role[role] for role in sorted(self._by_role, key=lambda r: r.value))

    def get(self, role: AgentRole) -> AgentDefinition | None:
        return self._by_role.get(role)


def _load(agents_dir: Path) -> dict[AgentRole, AgentDefinition]:
    if not agents_dir.is_dir():
        raise ConfigurationError(f"No existe el directorio de agentes: {agents_dir}.")

    definiciones: dict[AgentRole, AgentDefinition] = {}
    for yaml_path in sorted(agents_dir.glob("*/agent.yaml")):
        definicion = _parse_agent(yaml_path)
        if definicion.agent.role in definiciones:
            raise ConfigurationError(
                f"El rol '{definicion.agent.role.value}' está declarado por más de un agente."
            )
        definiciones[definicion.agent.role] = definicion

    if not definiciones:
        raise ConfigurationError(f"{agents_dir} no declara ningún agente.")

    return definiciones


def _parse_agent(yaml_path: Path) -> AgentDefinition:
    try:
        raw: Any = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"No se puede leer {yaml_path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigurationError(f"{yaml_path} debe ser un mapa de campos.")

    desconocidos = set(raw) - _ALLOWED_KEYS
    if desconocidos:
        raise ConfigurationError(
            f"{yaml_path} declara campos desconocidos: {', '.join(sorted(desconocidos))}."
        )

    role = _required_role(raw, yaml_path)
    execution = _required_execution(raw, yaml_path)
    provider = _required_str(raw, "provider", yaml_path)
    if provider not in KNOWN_PROVIDERS:
        conocidos = ", ".join(sorted(KNOWN_PROVIDERS))
        raise ConfigurationError(
            f"{yaml_path} declara un proveedor desconocido: '{provider}'. Válidos: {conocidos}."
        )

    agent = Agent(
        name=_required_str(raw, "name", yaml_path),
        role=role,
        provider=provider,
        model=_required_str(raw, "model", yaml_path),
        capabilities=_string_tuple(raw.get("capabilities"), "capabilities", yaml_path),
    )
    restrictions = _string_tuple(raw.get("restrictions"), "restrictions", yaml_path)

    prompt = _load_prompt(yaml_path.parent, execution)
    return AgentDefinition(
        agent=agent, execution=execution, restrictions=restrictions, prompt=prompt
    )


def _load_prompt(agent_dir: Path, execution: AgentExecution) -> str | None:
    """Carga `prompt.md` para los agentes LLM; `None` para los de Claude Code.

    Un agente `llm_provider` sin `prompt.md` es un error de configuración: su
    prompt de sistema vive versionado en disco, no en el código.
    """
    if execution is not AgentExecution.CLAUDE_CODE_ADAPTER:
        prompt_path = agent_dir / "prompt.md"
        try:
            texto = prompt_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ConfigurationError(
                f"Falta el prompt de sistema {prompt_path} del agente '{agent_dir.name}'."
            ) from exc
        if not texto.strip():
            raise ConfigurationError(f"El prompt {prompt_path} está vacío.")
        return texto
    return None


def _required_role(raw: dict[str, Any], yaml_path: Path) -> AgentRole:
    valor = _required_str(raw, "role", yaml_path)
    try:
        return AgentRole(valor)
    except ValueError as exc:
        conocidos = ", ".join(r.value for r in AgentRole)
        raise ConfigurationError(
            f"{yaml_path} declara un rol desconocido: '{valor}'. Válidos: {conocidos}."
        ) from exc


def _required_execution(raw: dict[str, Any], yaml_path: Path) -> AgentExecution:
    valor = _required_str(raw, "execution", yaml_path)
    try:
        return AgentExecution(valor)
    except ValueError as exc:
        conocidos = ", ".join(e.value for e in AgentExecution)
        raise ConfigurationError(
            f"{yaml_path} declara un modo de ejecución desconocido: "
            f"'{valor}'. Válidos: {conocidos}."
        ) from exc


def _required_str(raw: dict[str, Any], key: str, yaml_path: Path) -> str:
    valor = raw.get(key)
    if not isinstance(valor, str) or not valor.strip():
        raise ConfigurationError(f"{yaml_path} debe declarar '{key}' como una cadena no vacía.")
    return valor.strip()


def _string_tuple(value: Any, key: str, yaml_path: Path) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigurationError(f"{yaml_path}: '{key}' debe ser una lista.")
    return tuple(str(item) for item in value)
