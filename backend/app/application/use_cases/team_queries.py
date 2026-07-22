"""Consulta de la plantilla de equipo (ADR 0018).

Lectura pura del catálogo realmente cargado. No toca disco ni red: el
`YamlAgentCatalog` ya está en memoria (se cargó al arrancar y se recarga en
caliente al reasignar un rol).
"""

from __future__ import annotations

from app.domain.ports.team_roster import TeamMember, TeamRoster


class ListTeam:
    def __init__(self, roster: TeamRoster) -> None:
        self._roster = roster

    def execute(self) -> tuple[TeamMember, ...]:
        return self._roster.members()
