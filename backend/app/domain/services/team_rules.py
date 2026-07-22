"""Reglas de reasignación de la plantilla de equipo (ADR 0018).

Puras y sin efectos: deciden si un cambio de proveedor/modelo de un rol es
admisible, y traducen el nombre de proveedor del catálogo ("anthropic",
"openai", "gemini", "kimi") a la entrada del panel de proveedores
(`AIProviderId`) para poder comprobar que está activo con credencial.

Dos reglas duras:

- El rol **developer** ejecuta con el Claude Code Adapter, no con un
  `LLMProvider`: su proveedor es **fijo** (`anthropic`) y solo puede cambiarse el
  modelo. Un intento de cambiarle el proveedor se rechaza.
- Para el resto de roles, el proveedor debe ser uno **conocido** por el resolver
  y estar **activo con credencial en el panel**. Asignar un proveedor sin
  configurar se rechaza con un mensaje claro.
"""

from __future__ import annotations

from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_provider import AIProviderId
from app.domain.exceptions import DomainValidationError

#: Nombres de proveedor que el resolver sabe cablear (espejo de
#: `KNOWN_PROVIDERS` del catálogo YAML, expresado en el dominio).
LLM_PROVIDER_NAMES: frozenset[str] = frozenset({"openai", "anthropic", "gemini", "kimi"})

#: El proveedor de un rol se gestiona en el panel bajo este `AIProviderId`.
PANEL_PROVIDER_BY_NAME: dict[str, AIProviderId] = {
    "openai": AIProviderId.OPENAI,
    "anthropic": AIProviderId.ANTHROPIC,
    "gemini": AIProviderId.GOOGLE_GEMINI,
    "kimi": AIProviderId.MOONSHOT_KIMI,
}

#: El proveedor fijo del rol developer (ejecuta vía Claude Code Adapter).
DEVELOPER_PROVIDER = "anthropic"

DEVELOPER_PROVIDER_LOCKED = (
    "El rol developer ejecuta con el Claude Code Adapter: su proveedor es fijo "
    "(anthropic) y solo puede cambiarse el modelo."
)
EMPTY_MODEL = "El modelo no puede estar vacío."


def panel_provider_for(name: str) -> AIProviderId | None:
    """Entrada del panel que respalda el proveedor `name`, o `None` si el nombre
    no es uno de los proveedores de LLM conocidos."""
    return PANEL_PROVIDER_BY_NAME.get(name)


def is_provider_locked(role: AgentRole) -> bool:
    """True si el proveedor del rol no puede cambiarse (solo developer, hoy)."""
    return role is AgentRole.DEVELOPER


def validate_reassignment(
    role: AgentRole,
    *,
    new_provider: str,
    new_model: str,
    provider_available: bool,
) -> None:
    """Rechaza una reasignación inadmisible con `DomainValidationError`.

    `provider_available` lo calcula la aplicación consultando el registro y el
    cofre de credenciales (proveedor dado de alta, activo y con credencial). No se
    comprueba para el rol developer, cuyo proveedor es informativo y fijo.
    """
    if not new_model.strip():
        raise DomainValidationError(EMPTY_MODEL)

    if is_provider_locked(role):
        if new_provider != DEVELOPER_PROVIDER:
            raise DomainValidationError(DEVELOPER_PROVIDER_LOCKED)
        return

    if new_provider not in LLM_PROVIDER_NAMES:
        conocidos = ", ".join(sorted(LLM_PROVIDER_NAMES))
        raise DomainValidationError(
            f"Proveedor desconocido: '{new_provider}'. Válidos: {conocidos}."
        )

    if not provider_available:
        raise DomainValidationError(
            f"El proveedor '{new_provider}' no está activo con credencial en el panel. "
            "Configúralo y actívalo antes de asignarlo a un rol."
        )
