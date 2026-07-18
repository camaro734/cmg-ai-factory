"""Punto de entrada de la aplicación FastAPI.

La configuración se valida al construir la aplicación: si los ajustes,
config/projects.yaml o AFA_API_KEYS son inválidos, `create_app()` lanza y el
proceso no llega a servir ninguna petición.

Autenticación por API key en la cabecera X-API-Key. Todo `/api/v1` la exige;
`/health` es público. Ver docs/adr/0005-autenticacion-api-keys.md.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.error_handlers import register_error_handlers
from app.api.v1 import health
from app.api.v1.router import api_v1_router
from app.core.config import Settings, load_settings
from app.core.logging import configure_logging, get_logger
from app.infrastructure.auth.api_key_authenticator import ApiKeyAuthenticator
from app.infrastructure.config_files.yaml_project_catalog import YamlProjectCatalog
from app.infrastructure.git.local_repository_inspector import LocalRepositoryInspector

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings

    logger.info(
        "aplicacion_iniciada",
        environment=settings.environment,
        projects=len(app.state.project_catalog.list_all()),
        config_path=str(settings.projects_config_path),
        # Solo el número de identidades configuradas: nada de las claves.
        principals=len(settings.api_keys),
    )
    yield
    logger.info("aplicacion_detenida")


def create_app() -> FastAPI:
    # Una única carga de configuración, y antes de montar nada: una
    # configuración inválida impide construir la aplicación.
    settings = load_settings()
    configure_logging(
        level=settings.log_level,
        json_output=settings.environment != "development",
    )

    app = FastAPI(
        title="CMG AI Factory",
        description="Plataforma de ingeniería asistida por IA de CMG Hidráulica.",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.settings = settings
    app.state.project_catalog = YamlProjectCatalog(settings.projects_config_path)
    app.state.repository_inspector = LocalRepositoryInspector()
    app.state.authenticator = ApiKeyAuthenticator(settings.api_keys)

    # En desarrollo el frontend corre en otro origen; se restringe por configuración.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(api_v1_router)
    return app


# No se instancia la aplicación al importar el módulo: eso obligaría a tener una
# configuración válida solo para importarlo (herramientas, linters, tests).
# Se arranca con `uvicorn app.main:create_app --factory`.
