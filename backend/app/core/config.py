"""Configuración de la aplicación.

Se valida al arrancar: si algo falta o es inválido, el proceso no debe levantarse.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# app/core/config.py -> app/core -> app -> backend -> raíz del repositorio
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Ajustes leídos del entorno (prefijo AFA_) o de valores por defecto."""

    model_config = SettingsConfigDict(
        env_prefix="AFA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CMG AI Factory"
    version: str = "0.1.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    projects_config_path: Path = REPO_ROOT / "config" / "projects.yaml"

    # Orígenes permitidos por CORS en desarrollo.
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @field_validator("projects_config_path")
    @classmethod
    def _config_file_must_exist(cls, value: Path) -> Path:
        if not value.is_file():
            raise ValueError(f"No se encuentra el fichero de proyectos: {value}")
        return value


def load_settings() -> Settings:
    """Construye los ajustes. Lanza ValidationError si la configuración es inválida."""
    return Settings()
