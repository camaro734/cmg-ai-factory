"""Auditoría de Proveedores de IA en PostgreSQL (ADR 0012).

Adaptador alternativo a `JsonAIProviderAuditLog`, con el **mismo contrato**:
solo añade entradas (nunca reescribe ni borra), `list_all` las devuelve
ordenadas por `occurred_at`, y filtra por proveedor cuando se le pide. El
vocabulario de `action`/`outcome` sigue siendo cerrado en el dominio, no en la
base de datos. Nunca guarda una credencial ni el cuerpo de una respuesta.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
    AIProviderAuditLog,
)
from app.infrastructure.db.models import AIProviderAuditEntryModel
from app.infrastructure.db.timestamps import aware

logger = get_logger(__name__)


class PostgresAIProviderAuditLog(AIProviderAuditLog):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def record(self, entry: AIProviderAuditEntry) -> None:
        with self._session_factory() as session:
            session.add(
                AIProviderAuditEntryModel(
                    occurred_at=entry.occurred_at,
                    actor=entry.actor,
                    provider_id=entry.provider_id.value,
                    action=entry.action.value,
                    outcome=entry.outcome,
                )
            )
            session.commit()

    def list_all(self, provider_id: AIProviderId | None = None) -> tuple[AIProviderAuditEntry, ...]:
        with self._session_factory() as session:
            consulta = select(AIProviderAuditEntryModel)
            if provider_id is not None:
                consulta = consulta.where(
                    AIProviderAuditEntryModel.provider_id == provider_id.value
                )
            # Orden por instante, con el id sustituto como desempate estable:
            # reproduce el orden de inserción del JSONL cuando dos entradas
            # comparten `occurred_at`.
            consulta = consulta.order_by(
                AIProviderAuditEntryModel.occurred_at,
                AIProviderAuditEntryModel.id,
            )
            models = session.scalars(consulta).all()
            entradas = [_to_entity(model) for model in models]
            return tuple(entrada for entrada in entradas if entrada is not None)


def _to_entity(model: AIProviderAuditEntryModel) -> AIProviderAuditEntry | None:
    try:
        return AIProviderAuditEntry(
            occurred_at=aware(model.occurred_at),
            actor=model.actor,
            provider_id=AIProviderId(model.provider_id),
            action=AIProviderAuditAction(model.action),
            outcome=model.outcome,
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "entrada_de_auditoria_invalida",
            provider_id=model.provider_id,
            error=type(exc).__name__,
        )
        return None
