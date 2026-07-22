"""Puerto de auditoría de gobernanza de bloqueos (ADR 0016).

Registra QUIÉN resolvió un plan bloqueado, CÓMO y CUÁNDO: el motivo, las opciones
que la fábrica ofreció, cuál eligió el humano y qué se ejecutó. `GovernanceAction`
es un vocabulario cerrado a propósito, igual que la auditoría de proveedores de
IA: nunca la petición del usuario, ni el prompt, ni el valor de un secreto —solo
un digest de la descripción para correlacionar sin almacenarla, y datos de
vocabulario cerrado seguros de mostrar—.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.domain.exceptions import DomainValidationError


class GovernanceAction(StrEnum):
    """Qué hizo la gobernanza. Conjunto cerrado (ADR 0016, ampliado por el 0017)."""

    RESOLUTION_OFFERED = "resolution_offered"
    UNBLOCKED = "unblocked"
    REFORMULATED = "reformulated"
    SPLIT = "split"
    KEPT_BLOCKED = "kept_blocked"
    # Aprobación de un clic (ADR 0017): fusionar o rechazar un Pull Request, y el
    # autodespliegue que un admin dispara a mano.
    DELIVERY_APPROVED = "delivery_approved"
    DELIVERY_REJECTED = "delivery_rejected"
    DEPLOY_STARTED = "deploy_started"
    # Plantilla de equipo editable (ADR 0018): un admin reasignó el proveedor y/o
    # el modelo de un rol. Se registra el rol y la asignación elegida
    # (proveedor/modelo), nunca una credencial.
    ROSTER_UPDATED = "roster_updated"


@dataclass(frozen=True, slots=True)
class GovernanceAuditEntry:
    """Una entrada inmutable de auditoría de gobernanza.

    `description_digest` correlaciona con la petición sin guardarla. El resto es
    vocabulario cerrado o texto de regla escrito por nosotros: seguro de mostrar y
    de conservar. Nunca la descripción cruda, el prompt ni un secreto.
    """

    occurred_at: datetime
    actor: str
    action: GovernanceAction
    description_digest: str
    classification_rule: str
    block_category: str | None
    options_offered: tuple[str, ...]
    chosen_option: str | None
    outcome: str

    def __post_init__(self) -> None:
        if not self.actor.strip():
            raise DomainValidationError("Una entrada de auditoría necesita un actor.")
        if not self.description_digest.strip():
            raise DomainValidationError(
                "Una entrada de auditoría necesita el digest de la petición."
            )
        if not self.outcome.strip():
            raise DomainValidationError("Una entrada de auditoría necesita un desenlace.")


class GovernanceAuditLog(ABC):
    @abstractmethod
    def record(self, entry: GovernanceAuditEntry) -> None:
        """Añade una entrada inmutable. Nunca reescribe ni borra."""

    @abstractmethod
    def list_all(self) -> tuple[GovernanceAuditEntry, ...]:
        """Todas las entradas, de la más antigua a la más reciente."""
