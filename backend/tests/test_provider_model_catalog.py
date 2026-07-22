"""Listado de modelos por proveedor: parseo, fallo y caché (ADR 0018)."""

from __future__ import annotations

import asyncio
import json
import urllib.error
from typing import Any

import pytest

from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.provider_model_catalog import (
    ModelInfo,
    ProviderModelCatalog,
    ProviderModelCatalogError,
)
from app.infrastructure.ai_providers import http_model_catalog
from app.infrastructure.ai_providers.cached_model_catalog import CachedProviderModelCatalog
from app.infrastructure.ai_providers.http_model_catalog import HttpProviderModelCatalog

BASE = "https://api.test/v1"


class _FakeResponse:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def _patch_urlopen(monkeypatch: pytest.MonkeyPatch, payload: Any) -> None:
    def fake_urlopen(request: Any, timeout: float | None = None) -> _FakeResponse:
        return _FakeResponse(payload)

    monkeypatch.setattr(http_model_catalog.urllib.request, "urlopen", fake_urlopen)


def _list(provider_id: AIProviderId, credential: str = "SECRET-key") -> tuple[ModelInfo, ...]:
    catalog = HttpProviderModelCatalog()
    return asyncio.run(
        catalog.list_models(provider_id, credential=credential, base_url=BASE, timeout_seconds=5)
    )


def test_openai_style_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(monkeypatch, {"data": [{"id": "gpt-5.6"}, {"id": "gpt-4o"}]})
    models = _list(AIProviderId.OPENAI)
    assert [m.id for m in models] == ["gpt-5.6", "gpt-4o"]
    assert all(m.display_name is None for m in models)


def test_anthropic_display_name_captured(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(
        monkeypatch, {"data": [{"id": "claude-opus-4-8", "display_name": "Claude Opus 4.8"}]}
    )
    models = _list(AIProviderId.ANTHROPIC)
    assert models == (ModelInfo(id="claude-opus-4-8", display_name="Claude Opus 4.8"),)


def test_gemini_strips_models_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(
        monkeypatch,
        {"models": [{"name": "models/gemini-3.1-pro-preview", "displayName": "Gemini 3.1 Pro"}]},
    )
    models = _list(AIProviderId.GOOGLE_GEMINI)
    assert models == (ModelInfo(id="gemini-3.1-pro-preview", display_name="Gemini 3.1 Pro"),)


def test_kimi_is_openai_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(monkeypatch, {"data": [{"id": "kimi-k2.5"}]})
    assert _list(AIProviderId.MOONSHOT_KIMI) == (ModelInfo(id="kimi-k2.5"),)


def test_unsupported_provider_raises() -> None:
    with pytest.raises(ProviderModelCatalogError):
        _list(AIProviderId.ELEVENLABS)


def test_network_failure_raises_without_leaking_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(request: Any, timeout: float | None = None) -> _FakeResponse:
        raise urllib.error.URLError("sin conexión")

    monkeypatch.setattr(http_model_catalog.urllib.request, "urlopen", boom)
    with pytest.raises(ProviderModelCatalogError) as excinfo:
        _list(AIProviderId.OPENAI, credential="SECRET-key")
    assert "SECRET-key" not in str(excinfo.value)


def test_malformed_payload_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_urlopen(monkeypatch, {"unexpected": True})
    with pytest.raises(ProviderModelCatalogError):
        _list(AIProviderId.OPENAI)


# --- Caché ------------------------------------------------------------------


class _CountingCatalog(ProviderModelCatalog):
    def __init__(self) -> None:
        self.calls = 0

    async def list_models(
        self,
        provider_id: AIProviderId,
        *,
        credential: str,
        base_url: str | None,
        timeout_seconds: int,
    ) -> tuple[ModelInfo, ...]:
        self.calls += 1
        return (ModelInfo(id=f"m{self.calls}"),)


def test_cache_serves_within_ttl_and_refetches_after(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    inner = _CountingCatalog()
    cached = CachedProviderModelCatalog(inner, ttl_seconds=60.0, clock=lambda: now[0])

    async def call() -> tuple[ModelInfo, ...]:
        return await cached.list_models(
            AIProviderId.OPENAI, credential="k", base_url=BASE, timeout_seconds=5
        )

    first = asyncio.run(call())
    assert inner.calls == 1
    # Dentro del TTL: no vuelve a llamar.
    now[0] = 1030.0
    second = asyncio.run(call())
    assert inner.calls == 1
    assert second == first
    # Pasado el TTL: vuelve a llamar.
    now[0] = 1100.0
    asyncio.run(call())
    assert inner.calls == 2


def test_cache_does_not_store_failures() -> None:
    class _Flaky(ProviderModelCatalog):
        def __init__(self) -> None:
            self.calls = 0

        async def list_models(
            self,
            provider_id: AIProviderId,
            *,
            credential: str,
            base_url: str | None,
            timeout_seconds: int,
        ) -> tuple[ModelInfo, ...]:
            self.calls += 1
            raise ProviderModelCatalogError("boom")

    inner = _Flaky()
    cached = CachedProviderModelCatalog(inner, ttl_seconds=60.0, clock=lambda: 0.0)

    async def call() -> None:
        await cached.list_models(
            AIProviderId.OPENAI, credential="k", base_url=BASE, timeout_seconds=5
        )

    for _ in range(2):
        with pytest.raises(ProviderModelCatalogError):
            asyncio.run(call())
    assert inner.calls == 2  # cada intento vuelve a probar; el fallo no se cachea
