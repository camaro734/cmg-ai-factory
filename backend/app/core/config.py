"""Configuración de la aplicación.

Se valida al arrancar: si algo falta o es inválido, el proceso no debe levantarse.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.entities.role import Role

# app/core/config.py -> app/core -> app -> backend -> raíz del repositorio
REPO_ROOT = Path(__file__).resolve().parents[3]

# Longitud mínima de una API key. Con `secrets.token_urlsafe(32)` salen 43
# caracteres, así que el mínimo no estorba a una clave generada correctamente y
# sí rechaza contraseñas escritas a mano.
MIN_API_KEY_LENGTH = 32


class ApiKeyEntry(BaseModel):
    """Una API key con la identidad y el rol a los que da acceso.

    La clave es SecretStr: no aparece en repr(), ni en logs, ni al serializar el
    modelo por descuido.
    """

    principal_id: str = Field(min_length=1)
    role: Role
    key: SecretStr

    @model_validator(mode="after")
    def _entry_is_usable(self) -> ApiKeyEntry:
        """Validación en modo 'after' a propósito.

        Un validador de campo haría que pydantic incluyese el valor recibido en
        el mensaje de error, es decir, la clave en claro. En modo 'after' el
        valor reportado es esta instancia, cuyo repr enmascara el SecretStr.
        """
        if not self.principal_id.strip():
            raise ValueError("El principal_id no puede estar en blanco.")

        if len(self.key.get_secret_value()) < MIN_API_KEY_LENGTH:
            raise ValueError(f"Toda API key debe tener al menos {MIN_API_KEY_LENGTH} caracteres.")

        return self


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

    # Registro de workspaces (ADR 0007). No se exige que exista al arrancar: lo
    # crea el adaptador, con permisos 0700, la primera vez que se guarda algo.
    workspace_state_path: Path = Path("/opt/cmg-ai-factory/state/workspaces")

    # Registro de ejecuciones (ADR 0008). Mismo criterio: el adaptador lo crea
    # con permisos 0700 la primera vez que se guarda algo.
    execution_state_path: Path = Path("/opt/cmg-ai-factory/state/executions")

    # Orígenes permitidos por CORS en desarrollo.
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # AFA_API_KEYS, en JSON. Ver README.md y infra/.env.example.
    # Nunca se escribe una clave real en el repositorio.
    api_keys: list[ApiKeyEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _api_keys_are_usable(self) -> Settings:
        """Comprobaciones de arranque: si algo falla aquí, el proceso no levanta."""
        if not self.api_keys:
            raise ValueError(
                "AFA_API_KEYS debe declarar al menos una API key: "
                "la API no puede arrancar sin identidades configuradas."
            )

        principals = [entry.principal_id for entry in self.api_keys]
        if len(set(principals)) != len(principals):
            raise ValueError("Hay principal_id duplicados en AFA_API_KEYS.")

        secrets_used = [entry.key.get_secret_value() for entry in self.api_keys]
        if len(set(secrets_used)) != len(secrets_used):
            # No se indica cuál está repetida: eso filtraría información.
            raise ValueError("Hay API keys duplicadas en AFA_API_KEYS.")

        return self

    @field_validator("projects_config_path")
    @classmethod
    def _config_file_must_exist(cls, value: Path) -> Path:
        if not value.is_file():
            raise ValueError(f"No se encuentra el fichero de proyectos: {value}")
        return value


def load_settings() -> Settings:
    """Construye los ajustes. Lanza ValidationError si la configuración es inválida."""
    return Settings()
