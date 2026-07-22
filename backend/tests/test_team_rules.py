"""Reglas de reasignación de la plantilla (ADR 0018)."""

from __future__ import annotations

import pytest

from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_provider import AIProviderId
from app.domain.exceptions import DomainValidationError
from app.domain.services import team_rules


def test_panel_provider_mapping_covers_the_four_llm_providers() -> None:
    assert team_rules.panel_provider_for("openai") is AIProviderId.OPENAI
    assert team_rules.panel_provider_for("anthropic") is AIProviderId.ANTHROPIC
    assert team_rules.panel_provider_for("gemini") is AIProviderId.GOOGLE_GEMINI
    assert team_rules.panel_provider_for("kimi") is AIProviderId.MOONSHOT_KIMI
    assert team_rules.panel_provider_for("desconocido") is None


def test_only_developer_is_provider_locked() -> None:
    assert team_rules.is_provider_locked(AgentRole.DEVELOPER) is True
    for role in (AgentRole.CTO, AgentRole.QA, AgentRole.REVIEWER, AgentRole.SECURITY):
        assert team_rules.is_provider_locked(role) is False


def test_valid_reassignment_of_available_provider_passes() -> None:
    team_rules.validate_reassignment(
        AgentRole.REVIEWER,
        new_provider="gemini",
        new_model="gemini-3.1-pro-preview",
        provider_available=True,
    )


def test_empty_model_is_rejected() -> None:
    with pytest.raises(DomainValidationError):
        team_rules.validate_reassignment(
            AgentRole.REVIEWER, new_provider="gemini", new_model="   ", provider_available=True
        )


def test_developer_cannot_change_provider() -> None:
    with pytest.raises(DomainValidationError, match="developer"):
        team_rules.validate_reassignment(
            AgentRole.DEVELOPER,
            new_provider="openai",
            new_model="gpt-5.6",
            provider_available=True,
        )


def test_developer_may_change_only_the_model() -> None:
    # Con el proveedor fijo (anthropic) no se comprueba disponibilidad de panel:
    # su ejecución es el Claude Code Adapter, no un LLMProvider.
    team_rules.validate_reassignment(
        AgentRole.DEVELOPER,
        new_provider="anthropic",
        new_model="claude-sonnet-4-6",
        provider_available=False,
    )


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(DomainValidationError, match="desconocido"):
        team_rules.validate_reassignment(
            AgentRole.SECURITY,
            new_provider="hal9000",
            new_model="m",
            provider_available=True,
        )


def test_provider_without_credential_is_rejected() -> None:
    with pytest.raises(DomainValidationError, match="activo con credencial"):
        team_rules.validate_reassignment(
            AgentRole.SECURITY,
            new_provider="openai",
            new_model="gpt-5.6",
            provider_available=False,
        )
