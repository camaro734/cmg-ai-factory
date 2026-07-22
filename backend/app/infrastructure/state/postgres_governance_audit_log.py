"""Auditoría de gobernanza en PostgreSQL (ADR 0016, ADR 0012).

Adaptador alternativo a `JsonGovernanceAuditLog`, con el **mismo contrato**: solo
añade entradas (nunca reescribe ni borra) y `list_all` las devuelve ordenadas por
`occurred_at`. El vocabulario de `action` sigue siendo cerrado en el dominio, no
en la base de datos. Nunca guarda la petición cruda ni un secreto.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
    GovernanceAuditLog,
)
from app.infrastructure.db.models import GovernanceAuditEntryModel
from app.infrastructure.db.timestamps import aware

logger = get_logger(__name__)


class PostgresGovernanceAuditLog(GovernanceAuditLog):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def record(self, entry: GovernanceAuditEntry) -> None:
        with self._session_factory() as session:
            session.add(
                GovernanceAuditEntryModel(
                    occurred_at=entry.occurred_at,
                    actor=entry.actor,
                    action=entry.action.value,
                    description_digest=entry.description_digest,
                    classification_rule=entry.classification_rule,
                    block_category=entry.block_category,
                    options_offered=list(entry.options_offered),
                    chosen_option=entry.chosen_option,
                    outcome=entry.outcome,
                )
            )
            session.commit()

    def list_all(self) -> tuple[GovernanceAuditEntry, ...]:
        with self._session_factory() as session:
            consulta = select(GovernanceAuditEntryModel).order_by(
                GovernanceAuditEntryModel.occurred_at,
                GovernanceAuditEntryModel.id,
            )
            models = session.scalars(consulta).all()
            entradas = [_to_entity(model) for model in models]
            return tuple(entrada for entrada in entradas if entrada is not None)


def _to_entity(model: GovernanceAuditEntryModel) -> GovernanceAuditEntry | None:
    try:
        return GovernanceAuditEntry(
            occurred_at=aware(model.occurred_at),
            actor=model.actor,
            action=GovernanceAction(model.action),
            description_digest=model.description_digest,
            classification_rule=model.classification_rule,
            block_category=model.block_category,
            options_offered=tuple(str(o) for o in (model.options_offered or ())),
            chosen_option=model.chosen_option,
            outcome=model.outcome,
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning("entrada_de_gobernanza_invalida", error=type(exc).__name__)
        return None
