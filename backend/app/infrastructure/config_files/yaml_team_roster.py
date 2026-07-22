"""Plantilla de equipo respaldada por los `agent.yaml` (ADR 0018).

Lee la plantilla del `YamlAgentCatalog` ya cargado y, al reasignar un rol,
reescribe **en el propio `agent.yaml`** el valor de `provider` y `model`
preservando el resto del fichero (comentarios incluidos), recarga el catálogo en
caliente y avisa para que se reconstruyan los agentes de rol. La operación es
atómica: si la escritura o la recarga fallan, revierte el fichero.

La reescritura es una sustitución de valor **línea a línea** sobre las claves de
primer nivel `provider:` y `model:`, no un volcado YAML: así los comentarios y el
formato del fichero (que documentan decisiones) sobreviven al cambio.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from app.domain.entities.agent import AgentRole
from app.domain.ports.team_roster import TeamMember, TeamRoster, TeamRosterError
from app.domain.services import team_rules
from app.infrastructure.config_files.yaml_agent_catalog import AgentDefinition, YamlAgentCatalog

# Sustituye el valor de una clave YAML de primer nivel conservando la sangría (que
# aquí es nula), el espacio tras los dos puntos y cualquier comentario en línea.
_KEY_VALUE = r"^(?P<pre>{key}:[ \t]*)(?P<val>\S+)(?P<post>.*)$"


class YamlTeamRoster(TeamRoster):
    def __init__(self, catalog: YamlAgentCatalog, on_reload: Callable[[], None]) -> None:
        self._catalog = catalog
        self._on_reload = on_reload

    def members(self) -> tuple[TeamMember, ...]:
        return tuple(_to_member(definicion) for definicion in self._catalog.definitions())

    def member(self, role: AgentRole) -> TeamMember | None:
        definicion = self._catalog.get(role)
        return None if definicion is None else _to_member(definicion)

    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        path = self._catalog.path_for(role)
        if path is None:
            raise TeamRosterError(f"No existe un agent.yaml para el rol '{role.value}'.")

        original = path.read_text(encoding="utf-8")
        try:
            rewritten = _rewrite(original, provider=provider, model=model)
        except ValueError as exc:
            raise TeamRosterError(str(exc)) from exc

        path.write_text(rewritten, encoding="utf-8")
        try:
            self._catalog.reload()
            self._on_reload()
        except Exception as exc:
            # Deja el disco y la memoria como estaban: restaura el fichero y
            # recarga el catálogo válido de vuelta. Si esto también fallara, la
            # excepción se propaga (el catálogo en memoria seguía siendo el
            # anterior, porque `reload()` sustituye en bloque).
            path.write_text(original, encoding="utf-8")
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


def _rewrite(text: str, *, provider: str, model: str) -> str:
    """Devuelve `text` con `provider` y `model` sustituidos. Lanza `ValueError` si
    alguna de las dos claves no aparece exactamente una vez en primer nivel."""
    text = _replace_key(text, "provider", provider)
    text = _replace_key(text, "model", model)
    return text


def _replace_key(text: str, key: str, value: str) -> str:
    if not value or any(c.isspace() for c in value):
        raise ValueError(f"Valor inválido para '{key}': debe ser una palabra sin espacios.")

    pattern = re.compile(_KEY_VALUE.format(key=re.escape(key)), re.MULTILINE)
    matches = pattern.findall(text)
    if len(matches) != 1:
        raise ValueError(
            f"Se esperaba exactamente una clave '{key}:' de primer nivel en el agent.yaml."
        )

    return pattern.sub(lambda m: f"{m.group('pre')}{value}{m.group('post')}", text, count=1)
