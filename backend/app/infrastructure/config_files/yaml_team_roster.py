"""Plantilla de equipo: los `agent.yaml` como base, reasignaciones en `state/`.

Lee la plantilla del `YamlAgentCatalog` ya cargado. Al reasignar un rol, la
reasignación se guarda en `FileTeamOverrides` — FUERA del árbol desplegable
(ADR 0021), nunca en los `agent.yaml` versionados, que escribirlos ensuciaba el
checkout de producción y hacía abortar el `merge --ff-only` del autodespliegue —
y se recarga el catálogo en caliente, que la aplica por encima de la base. La
operación es atómica: si la recarga o la reconstrucción de los agentes de rol
fallan, se restaura el mapa de reasignaciones anterior y se recarga de vuelta.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from app.domain.entities.agent import AgentRole
from app.domain.ports.team_roster import TeamMember, TeamRoster, TeamRosterError
from app.domain.services import team_rules
from app.infrastructure.config_files.yaml_agent_catalog import (
    AgentDefinition,
    TeamOverride,
    YamlAgentCatalog,
)
from app.infrastructure.state.file_team_overrides import FileTeamOverrides


class YamlTeamRoster(TeamRoster):
    def __init__(
        self,
        catalog: YamlAgentCatalog,
        overrides: FileTeamOverrides,
        on_reload: Callable[[], None],
    ) -> None:
        self._catalog = catalog
        self._overrides = overrides
        self._on_reload = on_reload

    def members(self) -> tuple[TeamMember, ...]:
        return tuple(_to_member(definicion) for definicion in self._catalog.definitions())

    def member(self, role: AgentRole) -> TeamMember | None:
        definicion = self._catalog.get(role)
        return None if definicion is None else _to_member(definicion)

    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        if self._catalog.get(role) is None:
            raise TeamRosterError(f"El rol '{role.value}' no está declarado en el catálogo.")
        for nombre, valor in (("provider", provider), ("model", model)):
            if not valor or any(caracter.isspace() for caracter in valor):
                raise TeamRosterError(
                    f"Valor inválido para '{nombre}': debe ser una palabra sin espacios."
                )

        anteriores = self._overrides.load()
        nuevas = dict(anteriores)
        nuevas[role] = TeamOverride(provider=provider, model=model)

        self._overrides.replace_all(nuevas, now=datetime.now(UTC))
        try:
            self._catalog.reload()
            self._on_reload()
        except Exception as exc:
            # Deja el disco y la memoria como estaban: restaura el mapa de
            # reasignaciones anterior y recarga el catálogo válido de vuelta. Si
            # esto también fallara, la excepción se propaga (el catálogo en
            # memoria seguía siendo el anterior, porque `reload()` sustituye en
            # bloque).
            self._overrides.replace_all(anteriores, now=datetime.now(UTC))
            self._catalog.reload()
            raise TeamRosterError(
                "No se pudo aplicar la reasignación; se revirtió el cambio."
            ) from exc

        reloaded = self.member(role)
        if reloaded is None:  # defensa: el rol seguía existiendo antes de escribir
            raise TeamRosterError(f"El rol '{role.value}' desapareció tras recargar el catálogo.")
        return reloaded


def _to_member(definicion: AgentDefinition) -> TeamMember:
    agent = definicion.agent
    return TeamMember(
        role=agent.role,
        name=agent.name,
        description=definicion.description,
        provider=agent.provider,
        model=agent.model,
        execution=definicion.execution.value,
        provider_locked=team_rules.is_provider_locked(agent.role),
    )
