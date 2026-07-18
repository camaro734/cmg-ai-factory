"""Punto de entrada de la aplicación FastAPI.

La configuración se valida en el arranque: si los ajustes o config/projects.yaml
son inválidos, el lifespan lanza y el proceso no llega a servir peticiones.

SIN AUTENTICACIÓN. Ver docs/adr/0002-autenticacion-diferida.md: es obligatoria
antes de exponer la plataforma fuera de la red local.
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
from app.infrastructure.config_files.yaml_project_repository import YamlProjectRepository

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = load_settings()
    configure_logging(
        level=settings.log_level,
        json_output=settings.environment != "development",
    )

    repository = YamlProjectRepository(settings.projects_config_path)

    app.state.settings = settings
    app.state.project_repository = repository

    logger.info(
        "aplicacion_iniciada",
        environment=settings.environment,
        projects=len(repository.list_all()),
        config_path=str(settings.projects_config_path),
    )
    yield
    logger.info("aplicacion_detenida")


def create_app() -> FastAPI:
    app = FastAPI(
        title="CMG AI Factory",
        description="Plataforma de ingeniería asistida por IA de CMG Hidráulica.",
        version="0.1.0",
        lifespan=lifespan,
    )

    # En desarrollo el frontend corre en otro origen; se restringe por configuración.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=load_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(api_v1_router)
    return app


app = create_app()
