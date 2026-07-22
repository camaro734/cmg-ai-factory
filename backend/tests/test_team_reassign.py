"""Caso de uso de reasignación de un rol (ADR 0018), con dobles de prueba."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.application.use_cases.team_commands import ReassignTeamMember
from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_provider import AIProviderId, AIProviderSettings, default_settings
from app.domain.exceptions import DomainValidationError
from app.domain.ports.credential_vault import CredentialMetadata
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
)
from app.domain.ports.team_roster import TeamMember, TeamRosterError

FIXED_NOW = datetime(2026, 7, 22, 12, 0, tzinfo=UTC)


def _member(role: AgentRole, provider: str, model: str, *, locked: bool = False) -> TeamMember:
    return TeamMember(
        role=role,
        name=role.value,
        description="desc",
        provider=provider,
        model=model,
        execution="claude_code_adapter" if locked else "llm_provider",
        provider_locked=locked,
    )


class FakeRoster:
    def __init__(self, members: dict[AgentRole, TeamMember], *, fail: bool = False) -> None:
        self._members = members
        self._fail = fail
        self.reassign_calls: list[tuple[AgentRole, str, str]] = []

    def members(self) -> tuple[TeamMember, ...]:
        return tuple(self._members.values())

    def member(self, role: AgentRole) -> TeamMember | None:
        return self._members.get(role)

    def reassign(self, role: AgentRole, *, provider: str, model: str) -> TeamMember:
        self.reassign_calls.append((role, provider, model))
        if self._fail:
            raise TeamRosterError("no se pudo escribir")
        updated = replace(self._members[role], provider=provider, model=model)
        self._members[role] = updated
        return updated


class FakeRegistry:
    def __init__(self, enabled: set[AIProviderId]) -> None:
        self._enabled = enabled

    def get(self, provider_id: AIProviderId) -> AIProviderSettings | None:
        base = default_settings(provider_id, now=FIXED_NOW, actor="test")
        return replace(base, enabled=provider_id in self._enabled)

    def list_all(self) -> tuple[AIProviderSettings, ...]:
        return ()

    def save(self, settings: AIProviderSettings) -> None:  # pragma: no cover - no se usa
        raise AssertionError("no debería guardarse el registro al reasignar")


class FakeVault:
    def __init__(self, with_credential: set[AIProviderId]) -> None:
        self._with = with_credential

    def store(self, provider_id: AIProviderId, secret: str, *, now: datetime) -> None: ...

    def read(self, provider_id: AIProviderId) -> str | None:  # pragma: no cover
        return "SECRET" if provider_id in self._with else None

    def metadata(self, provider_id: AIProviderId) -> CredentialMetadata:
        return CredentialMetadata(
            has_credential=provider_id in self._with, updated_at=None, hint=None
        )

    def delete(self, provider_id: AIProviderId) -> None: ...


class FakeAudit:
    def __init__(self) -> None:
        self.entries: list[GovernanceAuditEntry] = []

    def record(self, entry: GovernanceAuditEntry) -> None:
        self.entries.append(entry)

    def list_all(self) -> tuple[GovernanceAuditEntry, ...]:
        return tuple(self.entries)


def _use_case(
    roster: FakeRoster,
    *,
    enabled: set[AIProviderId],
    credentials: set[AIProviderId],
    audit: FakeAudit,
) -> ReassignTeamMember:
    return ReassignTeamMember(
        roster,  # type: ignore[arg-type]
        FakeRegistry(enabled),  # type: ignore[arg-type]
        FakeVault(credentials),  # type: ignore[arg-type]
        audit,  # type: ignore[arg-type]
        lambda: FIXED_NOW,
    )


def test_happy_reassignment_writes_and_audits() -> None:
    roster = FakeRoster({AgentRole.REVIEWER: _member(AgentRole.REVIEWER, "gemini", "old")})
    audit = FakeAudit()
    use_case = _use_case(
        roster,
        enabled={AIProviderId.GOOGLE_GEMINI},
        credentials={AIProviderId.GOOGLE_GEMINI},
        audit=audit,
    )

    updated = use_case.execute(
        "reviewer", provider="gemini", model="gemini-3.1-pro-preview", actor="carlos"
    )

    assert updated.provider == "gemini"
    assert updated.model == "gemini-3.1-pro-preview"
    assert roster.reassign_calls == [(AgentRole.REVIEWER, "gemini", "gemini-3.1-pro-preview")]
    assert len(audit.entries) == 1
    entry = audit.entries[0]
    assert entry.action is GovernanceAction.ROSTER_UPDATED
    assert entry.actor == "carlos"
    assert entry.chosen_option == "gemini/gemini-3.1-pro-preview"


def test_developer_provider_change_rejected_without_audit_or_write() -> None:
    roster = FakeRoster(
        {AgentRole.DEVELOPER: _member(AgentRole.DEVELOPER, "anthropic", "m", locked=True)}
    )
    audit = FakeAudit()
    use_case = _use_case(roster, enabled=set(), credentials=set(), audit=audit)

    with pytest.raises(DomainValidationError, match="developer"):
        use_case.execute("developer", provider="openai", model="gpt-5.6", actor="carlos")

    assert roster.reassign_calls == []
    assert audit.entries == []


def test_provider_without_credential_rejected_without_audit() -> None:
    roster = FakeRoster({AgentRole.SECURITY: _member(AgentRole.SECURITY, "openai", "m")})
    audit = FakeAudit()
    # openai activado pero SIN credencial en el cofre.
    use_case = _use_case(roster, enabled={AIProviderId.OPENAI}, credentials=set(), audit=audit)

    with pytest.raises(DomainValidationError, match="activo con credencial"):
        use_case.execute("security", provider="openai", model="gpt-5.6", actor="carlos")

    assert roster.reassign_calls == []
    assert audit.entries == []


def test_unknown_role_is_not_found() -> None:
    roster = FakeRoster({})
    audit = FakeAudit()
    use_case = _use_case(roster, enabled=set(), credentials=set(), audit=audit)

    with pytest.raises(NotFoundError):
        use_case.execute("nope", provider="gemini", model="x", actor="carlos")

    assert audit.entries == []


def test_write_failure_is_conflict_without_audit() -> None:
    roster = FakeRoster(
        {AgentRole.REVIEWER: _member(AgentRole.REVIEWER, "gemini", "old")}, fail=True
    )
    audit = FakeAudit()
    use_case = _use_case(
        roster,
        enabled={AIProviderId.GOOGLE_GEMINI},
        credentials={AIProviderId.GOOGLE_GEMINI},
        audit=audit,
    )

    with pytest.raises(ConflictError):
        use_case.execute("reviewer", provider="gemini", model="nuevo", actor="carlos")

    # Se intentó escribir, pero al fallar no queda auditoría.
    assert roster.reassign_calls == [(AgentRole.REVIEWER, "gemini", "nuevo")]
    assert audit.entries == []
