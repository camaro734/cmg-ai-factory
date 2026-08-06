"""Reasignación de un rol de la plantilla (ADR 0018).

Un solo acto: cambiar el proveedor y el modelo de un rol. Valida en el dominio
(reglas duras de `team_rules`), comprueba contra el panel que el proveedor está
activo con credencial, persiste la reasignación fuera del árbol desplegable
(ADR 0021) y recarga en caliente (a través del `TeamRoster`), y **audita** el
cambio en el log de gobernanza (ADR 0016). La
auditoría se registra solo si la reasignación se completó: un rechazo de validación
o un fallo de escritura no dejan entrada.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities.agent import AgentRole
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.domain.ports.credential_vault import CredentialVault
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
    GovernanceAuditLog,
)
from app.domain.ports.team_roster import TeamMember, TeamRoster, TeamRosterError
from app.domain.services import execution_rules, team_rules

ROSTER_CLASSIFICATION_RULE = "Reasignación de proveedor/modelo de un rol del equipo (ADR 0018)."


class ReassignTeamMember:
    def __init__(
        self,
        roster: TeamRoster,
        registry: AIProviderRegistry,
        vault: CredentialVault,
        audit: GovernanceAuditLog,
        now: Callable[[], datetime],
    ) -> None:
        self._roster = roster
        self._registry = registry
        self._vault = vault
        self._audit = audit
        self._now = now

    def execute(self, role_value: str, *, provider: str, model: str, actor: str) -> TeamMember:
        role = _parse_role(role_value)
        if self._roster.member(role) is None:
            raise NotFoundError(f"No existe el rol '{role_value}' en la plantilla.")

        provider = provider.strip()
        model = model.strip()

        team_rules.validate_reassignment(
            role,
            new_provider=provider,
            new_model=model,
            provider_available=self._provider_available(provider),
        )

        try:
            updated = self._roster.reassign(role, provider=provider, model=model)
        except TeamRosterError as exc:
            raise ConflictError(str(exc)) from exc

        self._audit.record(
            GovernanceAuditEntry(
                occurred_at=self._now(),
                actor=actor,
                action=GovernanceAction.ROSTER_UPDATED,
                description_digest=execution_rules.description_digest(f"team:{role.value}"),
                classification_rule=ROSTER_CLASSIFICATION_RULE,
                block_category=None,
                options_offered=(),
                chosen_option=f"{provider}/{model}",
                outcome="reassigned",
            )
        )
        return updated

    def _provider_available(self, provider: str) -> bool:
        """True si el proveedor está dado de alta, activo y con credencial en el
        panel. Nunca lee el secreto: solo sus metadatos."""
        provider_id = team_rules.panel_provider_for(provider)
        if provider_id is None:
            return False
        entry = self._registry.get(provider_id)
        if entry is None or not entry.enabled:
            return False
        return self._vault.metadata(provider_id).has_credential


def _parse_role(role_value: str) -> AgentRole:
    try:
        return AgentRole(role_value)
    except ValueError as exc:
        raise NotFoundError(f"No existe el rol '{role_value}' en la plantilla.") from exc
