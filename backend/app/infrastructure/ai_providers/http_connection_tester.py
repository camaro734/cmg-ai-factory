"""Verificador de conexión genérico para Proveedores de IA.

Una única implementación de `ProviderConnectionTester` para todos los
proveedores del catálogo: interpreta el `ProviderHttpProfile` de cada uno
(cabecera o parámetro de autenticación, ruta de comprobación) y hace una única
petición GET, de solo lectura, sin SDK de terceros — igual que
`OpenAIProvider`.

### Sobre la credencial y la respuesta del proveedor

La credencial se usa solo para construir la cabecera o el parámetro de la
petición saliente; nunca se registra, ni aparece en `ConnectionTestOutcome`,
ni en ninguna excepción. El cuerpo de la respuesta del proveedor TAMPOCO se
expone ni se registra: podría contener cualquier cosa, y quien prueba una
conexión ya sabe qué proveedor es. `detail` es siempre uno de un vocabulario
fijo, construido aquí.
"""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.parse
import urllib.request

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_connection_tester import (
    ConnectionTestOutcome,
    ProviderConnectionTester,
)
from app.infrastructure.ai_providers.http_profiles import (
    AuthStyle,
    ProviderHttpProfile,
    get_http_profile,
)

logger = get_logger(__name__)

MISSING_BASE_URL_DETAIL = "Este proveedor necesita una URL base configurada para poder probarse."
UNAUTHORIZED_DETAIL = "El proveedor ha rechazado la credencial (no autorizada o sin permiso)."
UNEXPECTED_STATUS_DETAIL = "El proveedor ha respondido con un estado inesperado."
UNREACHABLE_DETAIL = "No se ha podido establecer conexión con el proveedor."
SUCCESS_DETAIL = "Conexión establecida correctamente."


class HttpConnectionTester(ProviderConnectionTester):
    async def test(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        model: str | None,
        timeout_seconds: int,
    ) -> ConnectionTestOutcome:
        if not base_url:
            return ConnectionTestOutcome(success=False, detail=MISSING_BASE_URL_DETAIL)

        profile = get_http_profile(provider_id)
        url = self._build_url(base_url, profile.health_path, profile.auth_style, credential)
        request = urllib.request.Request(  # noqa: S310 - URL construida a partir de config de admin
            url,
            method="GET",
            headers=self._build_headers(profile, credential),
        )

        return await asyncio.to_thread(
            self._attempt, provider_id, request, timeout_seconds=timeout_seconds
        )

    # --- Interno ------------------------------------------------------------

    def _attempt(
        self, provider_id: AIProviderId, request: urllib.request.Request, *, timeout_seconds: int
    ) -> ConnectionTestOutcome:
        try:
            with urllib.request.urlopen(  # noqa: S310 - misma URL de la petición ya construida
                request, timeout=timeout_seconds
            ) as response:
                if 200 <= response.status < 300:
                    return ConnectionTestOutcome(success=True, detail=SUCCESS_DETAIL)
                return ConnectionTestOutcome(success=False, detail=UNEXPECTED_STATUS_DETAIL)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return ConnectionTestOutcome(success=False, detail=UNAUTHORIZED_DETAIL)
            logger.info(
                "prueba_de_conexion_estado_inesperado",
                provider_id=provider_id.value,
                status=exc.code,
            )
            return ConnectionTestOutcome(success=False, detail=UNEXPECTED_STATUS_DETAIL)
        except urllib.error.URLError as exc:
            logger.info(
                "prueba_de_conexion_fallida",
                provider_id=provider_id.value,
                error=type(exc).__name__,
            )
            return ConnectionTestOutcome(success=False, detail=UNREACHABLE_DETAIL)

    @staticmethod
    def _build_headers(profile: ProviderHttpProfile, credential: str) -> dict[str, str]:
        headers = dict(profile.extra_headers)
        if profile.auth_style is AuthStyle.BEARER:
            headers["Authorization"] = f"Bearer {credential}"
        elif profile.auth_style is AuthStyle.HEADER_X_API_KEY:
            headers["x-api-key"] = credential
        elif profile.auth_style is AuthStyle.HEADER_XI_API_KEY:
            headers["xi-api-key"] = credential
        elif profile.auth_style is AuthStyle.HEADER_API_KEY:
            headers["api-key"] = credential
        elif profile.auth_style is AuthStyle.HEADER_X_SUBSCRIPTION_TOKEN:
            headers["X-Subscription-Token"] = credential
        elif profile.auth_style is AuthStyle.OPTIONAL_BEARER and credential:
            headers["Authorization"] = f"Bearer {credential}"
        return headers

    @staticmethod
    def _build_url(base_url: str, health_path: str, auth_style: AuthStyle, credential: str) -> str:
        url = base_url.rstrip("/") + health_path
        if auth_style is AuthStyle.QUERY_KEY:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}key={urllib.parse.quote(credential, safe='')}"
        return url
