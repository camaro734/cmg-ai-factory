"""Puerto de la plantilla de equipo editable (ADR 0018).

La plantilla es el conjunto de roles de la fábrica con su proveedor y modelo,
respaldada por `agents/<rol>/agent.yaml` (ADR 0013). Este puerto permite a la
aplicación **leerla** y **reasignar** un rol sin conocer el adaptador YAML ni la
recarga en caliente del catálogo.

`TeamMember` es un modelo de lectura de dominio: nunca lleva una credencial (el
catálogo no las conoce) ni el prompt de sistema. `execution` es una cadena de
vocabulario cerrado —"llm_provider" o "claude_code_adapter"— para que la interfaz
sepa si el proveedor de un rol se resuelve de verdad o es informativo.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.entities.agent import AgentRole


class TeamRosterError(Exception):
    """No se pudo reasignar un rol: la escritura o la recarga fallaron.

    El mensaje es seguro de mostrar a un administrador: nunca contiene rutas
    absolutas, credenciales ni el contenido crudo de un fichero.
    """


@dataclass(frozen=True, slots=True)
class TeamMember:
    """Un rol de la plantilla, tal y como está cargado ahora mismo.

    `provider_locked` es True cuando el proveedor del rol no puede cambiarse
    (developer, que ejecuta con el Claude Code Adapter): la interfaz lo usa para
    mostrar el proveedor fijo y permitir solo el cambio de modelo.
    """

    role: AgentRole
    name: str
    description: str
    provider: str
    model: str
    execution: str
    provider_locked: bool


class TeamRoster(ABC):
    @abstractmethod
    def members(self) -> tuple[TeamMember, ...]:
        """Todos los roles, en orden estable por rol."""

    @abstractmethod
    def member(self, role: AgentRole) -> TeamMember | None:
        """Un rol, o `None` si no está declarado."""

    @abstractmethod
    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        """Reasigna proveedor y modelo de un rol y recarga el catálogo en caliente.

        Persiste el cambio como reasignación de runtime fuera del árbol
        desplegable (ADR 0021) y recarga el catálogo (y los agentes de rol), que
        la aplica por encima del `agent.yaml` versionado. Es **atómica**: si la
        escritura o la recarga fallan, restaura las reasignaciones anteriores y
        lanza `TeamRosterError`. Devuelve el rol ya releído del catálogo
        recargado.
        """
