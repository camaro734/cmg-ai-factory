"""Registro de configuración de Proveedores de IA en ficheros JSON.

Mismo patrón que `JsonWorkspaceRegistry`: un fichero por proveedor, escritura
atómica, directorio a 0700 y ficheros a 0600. Nunca contiene una credencial —
eso vive en `CredentialVault`, en un directorio aparte—.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.domain.entities.ai_provider import (
    AIProviderId,
    AIProviderSettings,
    ProviderConnectionTestResult,
)
from app.domain.ports.ai_provider_registry import AIProviderRegistry
from app.infrastructure.state.json_records import (
    MANAGED_BY,
    read_json_record,
    write_json_record,
)

logger = get_logger(__name__)

RECORD_VERSION = 1


class JsonAIProviderRegistry(AIProviderRegistry):
    def __init__(self, root: Path) -> None:
        self._root = root

    def save(self, settings: AIProviderSettings) -> None:
        write_json_record(self._root, self._path_for(settings.provider_id), self._to_dict(settings))

    def get(self, provider_id: AIProviderId) -> AIProviderSettings | None:
        return self._load(self._path_for(provider_id))

    def list_all(self) -> tuple[AIProviderSettings, ...]:
        if not self._root.is_dir():
            return ()

        registros = [self._load(fichero) for fichero in sorted(self._root.glob("*.json"))]
        return tuple(registro for registro in registros if registro is not None)

    # --- Interno ------------------------------------------------------------

    def _path_for(self, provider_id: AIProviderId) -> Path:
        return self._root / f"{provider_id.value}.json"

    @staticmethod
    def _to_dict(settings: AIProviderSettings) -> dict[str, object]:
        last_test = settings.last_test
        return {
            "managed_by": MANAGED_BY,
            "version": RECORD_VERSION,
            "provider_id": settings.provider_id.value,
            "enabled": settings.enabled,
            "display_name": settings.display_name,
            "base_url": settings.base_url,
            "default_model": settings.default_model,
            "default_voice_id": settings.default_voice_id,
            "default_voice_model": settings.default_voice_model,
            "timeout_seconds": settings.timeout_seconds,
            "max_retries": settings.max_retries,
            "updated_at": settings.updated_at.isoformat(),
            "updated_by": settings.updated_by,
            "last_test": (
                None
                if last_test is None
                else {
                    "tested_at": last_test.tested_at.isoformat(),
                    "tested_by": last_test.tested_by,
                    "success": last_test.success,
                    "detail": last_test.detail,
                }
            ),
        }

    def _load(self, path: Path) -> AIProviderSettings | None:
        """Lee un registro. None si falta, es ilegible o no es nuestro.

        `has_credential`/`credential_updated_at` NO se leen de aquí: valen
        `False`/`None` en el objeto reconstruido y el caso de uso los refresca
        siempre desde `CredentialVault`, la única fuente de verdad.
        """
        datos: dict[str, Any] | None = read_json_record(path, log_label="registro_de_proveedor")
        if datos is None:
            return None

        try:
            last_test_data = datos.get("last_test")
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
                provider_id=AIProviderId(str(datos["provider_id"])),
                enabled=bool(datos["enabled"]),
                display_name=str(datos["display_name"]),
                base_url=(None if datos.get("base_url") is None else str(datos["base_url"])),
                default_model=(
                    None if datos.get("default_model") is None else str(datos["default_model"])
                ),
                default_voice_id=(
                    None
                    if datos.get("default_voice_id") is None
                    else str(datos["default_voice_id"])
                ),
                default_voice_model=(
                    None
                    if datos.get("default_voice_model") is None
                    else str(datos["default_voice_model"])
                ),
                timeout_seconds=int(datos["timeout_seconds"]),
                max_retries=int(datos["max_retries"]),
                has_credential=False,
                credential_updated_at=None,
                last_test=last_test,
                updated_at=datetime.fromisoformat(str(datos["updated_at"])),
                updated_by=str(datos["updated_by"]),
            )
        except (KeyError, ValueError) as exc:
            logger.warning(
                "registro_de_proveedor_invalido", file=path.name, error=type(exc).__name__
            )
            return None
