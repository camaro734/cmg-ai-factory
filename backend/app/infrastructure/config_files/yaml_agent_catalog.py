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

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from app.core.exceptions import ConfigurationError
from app.core.logging import get_logger
from app.domain.entities.agent import Agent, AgentRole

logger = get_logger(__name__)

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
class TeamOverride:
    """Una reasignación de proveedor/modelo hecha desde el panel (ADR 0021).

    Se aplica POR ENCIMA del `agent.yaml` versionado al cargar el catálogo. La
    define el consumidor (este catálogo); la persiste `FileTeamOverrides`, fuera
    del árbol desplegable.
    """

    provider: str
    model: str


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Un agente cargado desde su yaml, ya validado.

    `agent` es la entidad del dominio (nombre, rol, proveedor, modelo,
    capacidades). `description` es el texto descriptivo del rol (seguro de mostrar
    en la interfaz). `prompt` es el texto de `prompt.md` para los agentes
    `llm_provider`, y `None` para los `claude_code_adapter`, que no tienen uno.
    """

    agent: Agent
    execution: AgentExecution
    description: str
    restrictions: tuple[str, ...]
    prompt: str | None


class YamlAgentCatalog:
    """Todos los agentes declarados bajo un directorio `agents/`.

    Recargable en caliente (ADR 0018): `reload()` vuelve a leer y validar el
    directorio y sustituye el catálogo en bloque, de forma que una recarga fallida
    no deja el catálogo a medias (se valida entero antes de sustituir).

    `overrides_source`, si se aporta, se consulta en cada recarga y sus
    reasignaciones (proveedor/modelo por rol, hechas desde el panel) se aplican
    por encima de los `agent.yaml` (ADR 0021). Una reasignación inválida —rol
    sin declarar, proveedor desconocido, valor con espacios— se descarta con un
    aviso: el estado de runtime nunca impide cargar la plantilla versionada.
    """

    def __init__(
        self,
        agents_dir: Path,
        *,
        overrides_source: Callable[[], Mapping[AgentRole, TeamOverride]] | None = None,
    ) -> None:
        self._agents_dir = agents_dir
        self._overrides_source = overrides_source
        self._by_role: dict[AgentRole, AgentDefinition] = {}
        self._path_by_role: dict[AgentRole, Path] = {}
        self.reload()

    def reload(self) -> None:
        """Re-lee y valida el directorio, sustituyendo el catálogo en bloque."""
        by_role, path_by_role = _load(self._agents_dir)
        if self._overrides_source is not None:
            _apply_overrides(by_role, self._overrides_source())
        self._by_role = by_role
        self._path_by_role = path_by_role

    def definitions(self) -> tuple[AgentDefinition, ...]:
        return tuple(self._by_role[role] for role in sorted(self._by_role, key=lambda r: r.value))

    def get(self, role: AgentRole) -> AgentDefinition | None:
        return self._by_role.get(role)

    @property
    def agents_dir(self) -> Path:
        return self._agents_dir

    def path_for(self, role: AgentRole) -> Path | None:
        """Ruta del `agent.yaml` que declara `role`, o `None` si no está declarado."""
        return self._path_by_role.get(role)


def _apply_overrides(
    by_role: dict[AgentRole, AgentDefinition],
    overrides: Mapping[AgentRole, TeamOverride],
) -> None:
    """Aplica las reasignaciones del panel sobre las definiciones base, en sitio.

    Se valida aquí lo mismo que validaría el yaml: el proveedor debe ser
    conocido y los valores palabras sin espacios. Lo inválido se descarta con
    un aviso en vez de romper la carga: los `agent.yaml` versionados son
    siempre un punto de partida válido.
    """
    for role, override in overrides.items():
        definicion = by_role.get(role)
        if definicion is None:
            logger.warning("reasignacion_de_rol_no_declarado", role=role.value)
            continue
        if override.provider not in KNOWN_PROVIDERS:
            logger.warning(
                "reasignacion_con_proveedor_desconocido",
                role=role.value,
                provider=override.provider,
            )
            continue
        if not _is_single_word(override.provider) or not _is_single_word(override.model):
            logger.warning("reasignacion_con_valor_invalido", role=role.value)
            continue
        by_role[role] = replace(
            definicion,
            agent=replace(definicion.agent, provider=override.provider, model=override.model),
        )


def _is_single_word(value: str) -> bool:
    return bool(value) and not any(caracter.isspace() for caracter in value)


def _load(agents_dir: Path) -> tuple[dict[AgentRole, AgentDefinition], dict[AgentRole, Path]]:
    if not agents_dir.is_dir():
        raise ConfigurationError(f"No existe el directorio de agentes: {agents_dir}.")

    definiciones: dict[AgentRole, AgentDefinition] = {}
    rutas: dict[AgentRole, Path] = {}
    for yaml_path in sorted(agents_dir.glob("*/agent.yaml")):
        definicion = _parse_agent(yaml_path)
        if definicion.agent.role in definiciones:
            raise ConfigurationError(
                f"El rol '{definicion.agent.role.value}' está declarado por más de un agente."
            )
        definiciones[definicion.agent.role] = definicion
        rutas[definicion.agent.role] = yaml_path

    if not definiciones:
        raise ConfigurationError(f"{agents_dir} no declara ningún agente.")

    return definiciones, rutas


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
    description = _optional_str(raw.get("description"))

    prompt = _load_prompt(yaml_path.parent, execution)
    return AgentDefinition(
        agent=agent,
        execution=execution,
        description=description,
        restrictions=restrictions,
        prompt=prompt,
    )


def _optional_str(value: Any) -> str:
    """Cadena descriptiva ya recortada, o "" si no viene. El escalar plegado de
    YAML (`>`) llega con un salto final; se normaliza el espacio en blanco."""
    if value is None:
        return ""
    return " ".join(str(value).split())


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
