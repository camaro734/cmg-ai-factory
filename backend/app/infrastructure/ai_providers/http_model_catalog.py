"""Listado de modelos por proveedor sobre HTTP (ADR 0018).

Reutiliza el `ProviderHttpProfile` de "probar conexión" (misma autenticación y
misma ruta `/models`) para construir la petición, y solo cambia el **parseo** de
la respuesta, que difiere por proveedor:

- OpenAI / Kimi (compatibles con OpenAI): `{"data": [{"id": ...}]}`.
- Anthropic: `{"data": [{"id": ..., "display_name": ...}]}`.
- Gemini (Generative Language API, ListModels): `{"models": [{"name":
  "models/...", "displayName": ...}]}`.

Solo se soportan los cuatro proveedores de LLM del resolver; cualquier otro
`AIProviderId` lanza `ProviderModelCatalogError`. La credencial se usa solo para
la petición saliente: nunca se registra ni aparece en la excepción, y el cuerpo
de la respuesta no se expone —solo la lista normalizada—.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from typing import Any

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.provider_model_catalog import (
    ModelInfo,
    ProviderModelCatalog,
    ProviderModelCatalogError,
)
from app.infrastructure.ai_providers.http_connection_tester import HttpConnectionTester
from app.infrastructure.ai_providers.http_profiles import get_http_profile

logger = get_logger(__name__)

# Proveedores cuyo listado de modelos sabemos parsear (los cuatro del resolver).
_SUPPORTED = frozenset(
    {
        AIProviderId.OPENAI,
        AIProviderId.ANTHROPIC,
        AIProviderId.GOOGLE_GEMINI,
        AIProviderId.MOONSHOT_KIMI,
    }
)


class HttpProviderModelCatalog(ProviderModelCatalog):
    async def list_models(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        timeout_seconds: int,
    ) -> tuple[ModelInfo, ...]:
        if provider_id not in _SUPPORTED:
            raise ProviderModelCatalogError(
                f"No se sabe listar modelos del proveedor '{provider_id.value}'."
            )
        if not base_url:
            raise ProviderModelCatalogError("El proveedor no tiene una URL base configurada.")

        profile = get_http_profile(provider_id)
        # Reutiliza exactamente la construcción de URL y cabeceras del probador de
        # conexión: misma autenticación, misma ruta de solo lectura.
        url = HttpConnectionTester._build_url(  # noqa: SLF001 - construcción compartida a propósito
            base_url, profile.health_path, profile.auth_style, credential
        )
        request = urllib.request.Request(  # noqa: S310 - URL de config de admin
            url,
            method="GET",
            headers=HttpConnectionTester._build_headers(profile, credential),  # noqa: SLF001
        )
        payload = await asyncio.to_thread(self._fetch, provider_id, request, timeout_seconds)
        return _parse(provider_id, payload)

    def _fetch(
        self, provider_id: AIProviderId, request: urllib.request.Request, timeout_seconds: int
    ) -> Any:
        try:
            with urllib.request.urlopen(  # noqa: S310 - misma petición ya construida
                request, timeout=timeout_seconds
            ) as response:
                if not 200 <= response.status < 300:
                    raise ProviderModelCatalogError(
                        "El proveedor respondió con un estado inesperado."
                    )
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            # No se filtra el estado exacto ni el cuerpo: solo el tipo, en el log.
            logger.info(
                "listado_de_modelos_fallido",
                provider_id=provider_id.value,
                error=type(exc).__name__,
            )
            raise ProviderModelCatalogError("No se pudo obtener la lista de modelos.") from exc


def _parse(provider_id: AIProviderId, payload: Any) -> tuple[ModelInfo, ...]:
    if provider_id is AIProviderId.GOOGLE_GEMINI:
        return _parse_gemini(payload)
    return _parse_openai_style(provider_id, payload)


def _parse_openai_style(provider_id: AIProviderId, payload: Any) -> tuple[ModelInfo, ...]:
    """OpenAI, Kimi y Anthropic: `{"data": [{"id", "display_name"?}]}`."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise ProviderModelCatalogError("Respuesta de modelos con un formato inesperado.")
    modelos: list[ModelInfo] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id:
            continue
        display = item.get("display_name")
        modelos.append(
            ModelInfo(id=model_id, display_name=display if isinstance(display, str) else None)
        )
    return tuple(modelos)


def _parse_gemini(payload: Any) -> tuple[ModelInfo, ...]:
    """Gemini ListModels: `{"models": [{"name": "models/...", "displayName"?}]}`."""
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise ProviderModelCatalogError("Respuesta de modelos con un formato inesperado.")
    modelos: list[ModelInfo] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name:
            continue
        model_id = name.removeprefix("models/")
        display = item.get("displayName")
        modelos.append(
            ModelInfo(id=model_id, display_name=display if isinstance(display, str) else None)
        )
    return tuple(modelos)
