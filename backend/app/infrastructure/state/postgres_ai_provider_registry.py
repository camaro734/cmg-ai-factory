"""Registro de configuración de Proveedores de IA en PostgreSQL (ADR 0012).

Adaptador alternativo a `JsonAIProviderRegistry`, con el **mismo contrato**:
`save` sobrescribe de forma atómica (upsert por clave primaria) y nunca guarda
una credencial —eso vive cifrado en `CredentialVault`—. `has_credential` y
`credential_updated_at` valen `False`/`None` en el objeto reconstruido: el caso
de uso los refresca siempre desde el cofre, igual que con el adaptador JSON.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger
from app.domain.entities.ai_provider import (
    AIProviderId,
    AIProviderSettings,
    ProviderConnectionTestResult,
)
from app.domain.exceptions import DomainValidationError
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.infrastructure.db.models import RECORD_VERSION, AIProviderSettingsModel
from app.infrastructure.db.timestamps import aware

logger = get_logger(__name__)


class PostgresAIProviderRegistry(AIProviderRegistry):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get(self, provider_id: AIProviderId) -> AIProviderSettings | None:
        with self._session_factory() as session:
            model = session.get(AIProviderSettingsModel, provider_id.value)
            return _to_entity(model) if model is not None else None

    def list_all(self) -> tuple[AIProviderSettings, ...]:
        with self._session_factory() as session:
            models = session.scalars(
                select(AIProviderSettingsModel).order_by(AIProviderSettingsModel.provider_id)
            ).all()
            registros = [_to_entity(model) for model in models]
            return tuple(registro for registro in registros if registro is not None)

    def save(self, settings: AIProviderSettings) -> None:
        with self._session_factory() as session:
            session.merge(_to_model(settings))
            session.commit()


# --- Traducción dominio <-> ORM --------------------------------------------


def _to_model(settings: AIProviderSettings) -> AIProviderSettingsModel:
    last_test = settings.last_test
    return AIProviderSettingsModel(
        provider_id=settings.provider_id.value,
        enabled=settings.enabled,
        display_name=settings.display_name,
        base_url=settings.base_url,
        default_model=settings.default_model,
        default_voice_id=settings.default_voice_id,
        default_voice_model=settings.default_voice_model,
        timeout_seconds=settings.timeout_seconds,
        max_retries=settings.max_retries,
        last_test=(
            None
            if last_test is None
            else {
                "tested_at": last_test.tested_at.isoformat(),
                "tested_by": last_test.tested_by,
                "success": last_test.success,
                "detail": last_test.detail,
            }
        ),
        updated_at=settings.updated_at,
        updated_by=settings.updated_by,
        record_version=RECORD_VERSION,
    )


def _to_entity(model: AIProviderSettingsModel) -> AIProviderSettings | None:
    try:
        last_test_data = model.last_test
        last_test = (
            None
            if not last_test_data
            else ProviderConnectionTestResult(
                tested_at=datetime.fromisoformat(str(last_test_data["tested_at"])),
                tested_by=str(last_test_data["tested_by"]),
                success=bool(last_test_data["success"]),
                detail=str(last_test_data["detail"]),
            )
        )

        return AIProviderSettings(
            provider_id=AIProviderId(model.provider_id),
            enabled=model.enabled,
            display_name=model.display_name,
            base_url=model.base_url,
            default_model=model.default_model,
            default_voice_id=model.default_voice_id,
            default_voice_model=model.default_voice_model,
            timeout_seconds=model.timeout_seconds,
            max_retries=model.max_retries,
            has_credential=False,
            credential_updated_at=None,
            last_test=last_test,
            updated_at=aware(model.updated_at),
            updated_by=model.updated_by,
        )
    except (DomainValidationError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "registro_de_proveedor_invalido",
            provider_id=model.provider_id,
            error=type(exc).__name__,
        )
        return None
