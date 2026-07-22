"""Caché en memoria del listado de modelos por proveedor (ADR 0018).

Envuelve un `ProviderModelCatalog` y guarda el resultado unos minutos, para no
golpear la API del proveedor cada vez que se abre el selector de modelos. Solo se
cachean los **éxitos**: un fallo no se guarda, para que el siguiente intento
vuelva a probar. La clave es el `AIProviderId`; la ventana de desactualización la
acota el TTL.

El reloj es inyectable (`time.monotonic` por defecto) para poder probar la
expiración sin dormir. Un `asyncio.Lock` por proveedor evita que varias peticiones
concurrentes disparen a la vez la misma llamada saliente.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.provider_model_catalog import ModelInfo, ProviderModelCatalog

DEFAULT_TTL_SECONDS = 300.0


class CachedProviderModelCatalog(ProviderModelCatalog):
    def __init__(
        self,
        inner: ProviderModelCatalog,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._inner = inner
        self._ttl = ttl_seconds
        self._clock = clock
        self._cache: dict[AIProviderId, tuple[float, tuple[ModelInfo, ...]]] = {}
        self._locks: dict[AIProviderId, asyncio.Lock] = {}

    async def list_models(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        timeout_seconds: int,
    ) -> tuple[ModelInfo, ...]:
        cached = self._fresh(provider_id)
        if cached is not None:
            return cached

        lock = self._locks.setdefault(provider_id, asyncio.Lock())
        async with lock:
            # Otra corrutina pudo poblar la caché mientras esperábamos el cerrojo.
            cached = self._fresh(provider_id)
            if cached is not None:
                return cached

            models = await self._inner.list_models(
                provider_id,
                credential=credential,
                base_url=base_url,
                timeout_seconds=timeout_seconds,
            )
            self._cache[provider_id] = (self._clock() + self._ttl, models)
            return models

    def _fresh(self, provider_id: AIProviderId) -> tuple[ModelInfo, ...] | None:
        entry = self._cache.get(provider_id)
        if entry is None:
            return None
        expires_at, models = entry
        if self._clock() >= expires_at:
            del self._cache[provider_id]
            return None
        return models
