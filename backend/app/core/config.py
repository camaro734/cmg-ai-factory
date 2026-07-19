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


#: Raíces bajo las que trabajan los agentes. Nada de aquí puede estar en el PATH
#: de un comando: son directorios donde un agente escribe.
AGENT_WRITABLE_ROOTS = (
    Path("/opt/cmg-ai-factory/workspaces"),
    Path("/opt/cmg-ai-factory/projects"),
)


def _is_agent_writable(entry: str) -> bool:
    """True si la entrada del PATH cae en un área donde escriben los agentes.

    Comparación puramente léxica, sin tocar el disco: la validación de arranque
    no debe depender de qué exista en la máquina, y estas rutas son fijas.
    """
    candidata = Path(entry)
    return any(candidata == raiz or candidata.is_relative_to(raiz) for raiz in AGENT_WRITABLE_ROOTS)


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

    # Command Runner (ADR 0009). Mismo criterio que los anteriores.
    command_run_state_path: Path = Path("/opt/cmg-ai-factory/state/command_runs")
    command_lock_path: Path = Path("/opt/cmg-ai-factory/state/locks")

    # PATH del proceso que ejecuta un comando del catálogo. **No se hereda el
    # del servidor**: se declara aquí y se valida al arrancar.
    #
    # El valor por defecto es deliberadamente el mínimo del sistema, sin la ruta
    # de `uv` ni la de Node: esas dependen de la máquina, y codificar el `$HOME`
    # de un usuario concreto aquí haría que el fichero versionado dejara de
    # valer en cualquier otro sitio. Se declaran en `AFA_COMMAND_RUNNER_PATH`
    # (ver `infra/.env.example`, que trae la línea de este servidor).
    #
    # Consecuencia asumida: sin esa variable, `uv run …` y `npm …` no se
    # encuentran y el comando falla con un mensaje claro. Es preferible a
    # ampliar el PATH por defecto con directorios que aquí no se pueden validar.
    command_runner_path: str = "/usr/local/bin:/usr/bin:/bin"

    # HOME del proceso que ejecuta un comando. Propio de la fábrica, nunca el
    # del usuario: ahí viven ~/.ssh y ~/.config, que ningún comando de un
    # proyecto tiene por qué poder leer si podemos evitarlo.
    command_runner_home: Path = Path("/opt/cmg-ai-factory/state/command-home")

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

    @field_validator("command_runner_path")
    @classmethod
    def _runner_path_is_usable(cls, value: str) -> str:
        """El PATH de los comandos se valida al arrancar, no al usarse.

        Un directorio relativo en el PATH se resolvería contra el directorio de
        trabajo del comando —es decir, contra un workspace donde un agente puede
        haber escrito— y convertiría cualquier fichero ejecutable de ese
        directorio en un binario candidato. Se rechaza al arrancar.
        """
        entradas = [entrada for entrada in value.split(":") if entrada]
        if not entradas:
            raise ValueError("AFA_COMMAND_RUNNER_PATH no puede estar vacío.")

        # El directorio actual va antes que la comprobación genérica: también es
        # una ruta relativa, pero decir "no puede incluir el directorio actual"
        # es más útil que "hay una entrada relativa", y es el caso peligroso por
        # excelencia — se resolvería contra el workspace.
        if "." in entradas:
            raise ValueError("AFA_COMMAND_RUNNER_PATH no puede incluir el directorio actual.")

        relativas = [entrada for entrada in entradas if not Path(entrada).is_absolute()]
        if relativas:
            raise ValueError(
                "AFA_COMMAND_RUNNER_PATH solo admite directorios absolutos; "
                f"hay {len(relativas)} entrada(s) relativa(s)."
            )

        # Los comodines no los expande nadie: el PATH no pasa por una shell, así
        # que '/opt/*/bin' sería un directorio con un asterisco en el nombre. Se
        # rechaza porque quien lo escribe cree que hace otra cosa, y confiar en
        # un PATH que no significa lo que parece es peor que no tenerlo.
        with_wildcards = [e for e in entradas if any(c in e for c in "*?[]")]
        if with_wildcards:
            raise ValueError(
                "AFA_COMMAND_RUNNER_PATH no admite comodines: el PATH no pasa "
                "por una shell y no se expanden."
            )

        # Un directorio donde un agente puede escribir es un directorio donde
        # puede dejar un binario con el nombre de una herramienta legítima.
        inseguros = [e for e in entradas if _is_agent_writable(e)]
        if inseguros:
            raise ValueError(
                "AFA_COMMAND_RUNNER_PATH incluye directorios donde los agentes "
                "escriben (workspaces o repositorios de proyecto). Un binario "
                "dejado ahí suplantaría a una herramienta legítima."
            )

        # Un duplicado no rompe la búsqueda, pero delata que la lista se ha
        # editado a ciegas — y la lista es justo lo que debería revisarse entera.
        if len(set(entradas)) != len(entradas):
            raise ValueError("AFA_COMMAND_RUNNER_PATH repite algún directorio.")

        return ":".join(entradas)


def load_settings() -> Settings:
    """Construye los ajustes. Lanza ValidationError si la configuración es inválida."""
    return Settings()
