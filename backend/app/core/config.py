"""Configuración de la aplicación.

Se valida al arrancar: si algo falta o es inválido, el proceso no debe levantarse.
"""

from __future__ import annotations

import base64
import binascii
import os
from pathlib import Path
from typing import Literal, NoReturn

from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.entities.role import Role

# app/core/config.py -> app/core -> app -> backend -> raíz del repositorio
REPO_ROOT = Path(__file__).resolve().parents[3]

# Longitud mínima de una API key. Con `secrets.token_urlsafe(32)` salen 43
# caracteres, así que el mínimo no estorba a una clave generada correctamente y
# sí rechaza contraseñas escritas a mano.
MIN_API_KEY_LENGTH = 32

#: Techo duro del plazo de un agente, y también su valor por defecto. La petición
#: HTTP se mantiene abierta todo ese tiempo (ADR 0010): por encima de quince
#: minutos deja de ser razonable pedírselo a un cliente o a un proxy inverso.
MAX_AGENT_TIMEOUT_SECONDS = 900
# El pipeline corre en segundo plano (ADR 0014): ninguna petición HTTP espera
# a sus rondas, así que el techo del camino síncrono no aplica. Una hora sigue
# siendo un techo: por encima, algo va mal y hay que trocear la tarea.
MAX_PIPELINE_AGENT_TIMEOUT_SECONDS = 3600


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


def _raise_masked_config_error(field: str, message: str) -> NoReturn:
    """Lanza un error de validación **sin que el valor recibido viaje en él**.

    Cuando un validador de pydantic lanza, pydantic guarda en el error el `input`
    CRUDO del campo (o, en un `model_validator`, el dict entero del modelo) y lo
    sirve tal cual por los tres canales: `str(exc)`, `exc.errors()` y
    `exc.json()`. Enmascarar el campo como `SecretStr` **no basta**: lo que
    pydantic retiene es la cadena original, no el objeto enmascarado, así que la
    contraseña de `AFA_DATABASE_URL` o una API key acabarían en `exc.errors()` /
    `exc.json()` aunque no aparezcan en `str(exc)` (que además solo las oculta
    por truncado, algo incidental y frágil).

    La única forma de cerrarlo en TODOS los canales es no dejar que pydantic
    construya el error a partir del valor: lo construimos aquí con un `input`
    fijo y neutro. Sigue siendo una `ValidationError` de pydantic —el arranque
    falla igual y los `match=` sobre el mensaje siguen valiendo—, pero el secreto
    no forma parte de ella.
    """
    raise ValidationError.from_exception_data(
        "Settings",
        [
            InitErrorDetails(
                type=PydanticCustomError("afa_config_error", message),
                loc=(field,),
                input="<oculto: no se muestra por seguridad>",
            )
        ],
    )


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
        """Comprobaciones de la entrada, **sin exponer la clave**.

        El `repr` de esta instancia enmascara la clave (`SecretStr`), pero eso no
        alcanza al error: pydantic guardaría el `input` crudo del modelo —un dict
        con la clave en claro— y lo serviría por `str(exc)`, `exc.errors()` y
        `exc.json()`. Por eso, si algo no cuadra, no dejamos que pydantic
        construya el error a partir de ese input: lo construimos con un valor
        enmascarado (`_raise_masked_config_error`).
        """
        if not self.principal_id.strip():
            _raise_masked_config_error("principal_id", "El principal_id no puede estar en blanco.")

        if len(self.key.get_secret_value()) < MIN_API_KEY_LENGTH:
            _raise_masked_config_error(
                "key", f"Toda API key debe tener al menos {MIN_API_KEY_LENGTH} caracteres."
            )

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

    # Catálogo de agentes de rol (agents/<rol>/agent.yaml). Se carga entero al
    # arrancar, igual que los proyectos: un yaml o un prompt.md inválido impide
    # construir la aplicación en vez de fallar en la primera invocación.
    agents_config_dir: Path = REPO_ROOT / "agents"

    # Reasignaciones de la plantilla hechas desde el panel (proveedor/modelo por
    # rol). Viven FUERA del árbol desplegable a propósito: escribirlas en los
    # agent.yaml versionados ensuciaba el checkout de producción y hacía abortar
    # el `git merge --ff-only` del autodespliegue (ADR 0021). El adaptador crea
    # el fichero, con permisos 0600, la primera vez que se reasigna algo.
    team_overrides_path: Path = Path("/opt/cmg-ai-factory/state/team/overrides.json")

    # Registro de workspaces (ADR 0007). No se exige que exista al arrancar: lo
    # crea el adaptador, con permisos 0700, la primera vez que se guarda algo.
    workspace_state_path: Path = Path("/opt/cmg-ai-factory/state/workspaces")

    # Registro de ejecuciones (ADR 0008). Mismo criterio: el adaptador lo crea
    # con permisos 0700 la primera vez que se guarda algo.
    execution_state_path: Path = Path("/opt/cmg-ai-factory/state/executions")

    # Command Runner (ADR 0009). Mismo criterio que los anteriores.
    command_run_state_path: Path = Path("/opt/cmg-ai-factory/state/command_runs")
    command_lock_path: Path = Path("/opt/cmg-ai-factory/state/locks")

    # --- Pipeline del ciclo de vida completo (ADR 0014) --------------------

    # Registro de pipelines. Mismo criterio que los demás registros: lo crea el
    # adaptador (JSON o Postgres, según `AFA_DATABASE_URL`, ver ADR 0012) la
    # primera vez que se guarda algo.
    pipeline_state_path: Path = Path("/opt/cmg-ai-factory/state/pipelines")

    # Directorio donde el revisor deja sus informes en markdown (reports/ del
    # flujo obligatorio de AGENTS.md). Propio de la fábrica: lo crea el almacén
    # con permisos 0700 al primer guardado.
    reports_path: Path = Path("/opt/cmg-ai-factory/state/reports")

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

    # --- Claude Code Adapter (ADR 0010) ------------------------------------

    # Registro de ejecuciones de agente. Mismo criterio que los anteriores: lo
    # crea el adaptador, con permisos 0700, la primera vez que se guarda algo.
    agent_run_state_path: Path = Path("/opt/cmg-ai-factory/state/agent_runs")

    # PATH del proceso del agente. Deliberadamente **más estrecho** que el del
    # Command Runner: el binario de Claude Code llega como ruta absoluta ya
    # validada, así que aquí no hace falta encontrar nada. No se declaran ni la
    # ruta de `uv` ni la de Node.
    agent_runner_path: str = "/usr/local/bin:/usr/bin:/bin"

    # HOME del proceso del agente, y sitio donde vive su sesión OAuth. Propio de
    # la fábrica, nunca el del usuario: ahí están ~/.ssh y ~/.config.
    #
    # La sesión se prepara A MANO, una sola vez, después del merge. La plataforma
    # NO copia nada desde ~/.claude: un adaptador que copiara credenciales del
    # usuario sería justo lo que el ADR 0010 existe para evitar.
    agent_home: Path = Path("/opt/cmg-ai-factory/state/agent-home")

    # Ruta ABSOLUTA al binario de Claude Code. Sin declarar, el adaptador queda
    # desactivado y el endpoint responde 409: es un fallo mucho más seguro que
    # resolver `claude` por el PATH en tiempo de ejecución.
    claude_binary_path: Path | None = None

    # Plazo del agente en el camino SÍNCRONO (la petición HTTP queda abierta).
    # Por defecto 900 s, y 900 s es también el techo duro.
    agent_timeout_seconds: int = MAX_AGENT_TIMEOUT_SECONDS

    # Plazo del developer en las rondas del PIPELINE (segundo plano, sin
    # petición abierta): más holgado, para que una tarea ambiciosa quepa en una
    # ronda. Una tarea real agotó presupuesto y plazo el 2026-08-06.
    pipeline_agent_timeout_seconds: int = 2700

    # Techo de gasto por ejecución. Sustituye a `--max-turns`, que no existe en
    # la versión instalada de Claude Code (ver ADR 0010).
    agent_max_budget_usd: float = 5.0

    # --- Bucle de corrección automática del pipeline (ADR 0015) -------------

    # Máximo de rondas de corrección cuando qa rechaza en el pipeline. Cada ronda
    # reinvoca al developer sobre el mismo workspace con los fallos concretos y
    # repite seguridad → verificaciones → qa. Por defecto **2**. `0` desactiva el
    # bucle (qa rojo → `failed` de inmediato, como en el ADR 0014). El máximo duro
    # es 5: cada ronda gasta presupuesto y tiempo del developer, y un bucle sin
    # freno es un agujero de coste, no una funcionalidad. Un veto de seguridad
    # NUNCA entra al bucle, tenga el valor que tenga (ADR 0015).
    pipeline_max_repairs: int = 2

    # Tope de rondas de diseño de una tarea visual (ADR 0019): el mockup inicial
    # más las iteraciones por petición de cambios. Por defecto **3**. Agotadas, la
    # persona solo puede aprobar o saltar. El máximo duro es 5: cada ronda gasta
    # una invocación del diseñador. `0` no desactiva la fase (una tarea visual
    # siempre genera el mockup inicial), pero impide pedir cambios.
    max_design_rounds: int = 3

    # --- Fase de investigación previa (ADR 0020) ----------------------------

    # Máximo de búsquedas web por informe del Investigador. Cada búsqueda gasta
    # cuota del buscador y engorda el prompt del informe; el techo duro es 20.
    research_max_queries: int = 8

    # Tope de rondas de investigación (informe inicial + "pedir más"). Por
    # defecto **2**, como las rondas de diseño pero más corto: ampliar un informe
    # gasta búsquedas además de invocaciones. `0` no desactiva la fase (una tarea
    # con investigación siempre genera el informe inicial), pero impide ampliar.
    max_research_rounds: int = 2

    # Timeout propio de cada búsqueda web del Investigador, en segundos. Una
    # búsqueda no es una generación: esperar más de un minuto no aporta.
    research_search_timeout_seconds: int = 15

    # --- Ejecuciones en segundo plano (fase 1) ------------------------------

    # Interruptor del lanzamiento en segundo plano del agente. Por defecto
    # **desactivado**: sin él, `POST .../agents/claude/start` responde 409 y el
    # único camino sigue siendo el síncrono de siempre (ADR 0010). Activarlo no
    # exige ninguna credencial nueva: solo pone en marcha el `ThreadBackgroundRunner`.
    background_execution_enabled: bool = False

    # Cuántos trabajos en segundo plano pueden correr a la vez en el proceso.
    # El bloqueo global del agente ya impide más de uno a la vez en toda la
    # fábrica; esto solo evita agotar hilos si además hay una entrega en curso.
    background_max_workers: int = 4

    # Registro de entregas (fase 1 de ejecuciones en segundo plano). Mismo
    # criterio que los demás: lo crea el adaptador, con permisos 0700, la
    # primera vez que se guarda algo.
    delivery_state_path: Path = Path("/opt/cmg-ai-factory/state/deliveries")

    # --- Entrega / Pull Request (ADR 0011) ---------------------------------

    # Interruptor de la fase de entrega (commit, push, Pull Request). Por defecto
    # **desactivada**: sin activarla, el endpoint responde 409, igual que el
    # adaptador de Claude sin su binario. Es deliberado — la entrega escribe en
    # el remoto y abre Pull Requests, así que no debe estar operativa hasta que
    # un administrador haya preparado las credenciales de GitHub **en el
    # servidor**, fuera de la plataforma y nunca por variables de entorno de este
    # proceso. Mientras esté en False, ninguna credencial hace falta ni se toca.
    delivery_enabled: bool = False

    # HOME propio del publicador de commits/push (`LocalGitPublisher`). Ahí
    # viven `~/.gitconfig` (identidad del autor) y `~/.ssh` (clave de despliegue
    # y su `known_hosts`), preparados a mano por un administrador **en el
    # servidor**, igual que la sesión OAuth de Claude Code (ADR 0010). Nunca se
    # copia el HOME del proceso servidor.
    delivery_git_home: Path = Path("/opt/cmg-ai-factory/state/delivery-git-home")

    # PATH del proceso que ejecuta `git add`/`commit`/`push`. Mismo criterio que
    # los demás PATH declarados: absoluto, sin comodines, sin directorios donde
    # escriben los agentes.
    delivery_git_runner_path: str = "/usr/local/bin:/usr/bin:/bin"

    # Ruta ABSOLUTA al binario de GitHub CLI ('gh'), usado para abrir Pull
    # Requests. Sin declarar, el proveedor de GitHub no puede activarse: se
    # exige cuando `delivery_enabled` es verdadero (ver validador de abajo). El
    # binario no se resuelve nunca por PATH en tiempo de ejecución.
    delivery_gh_binary_path: Path | None = None

    # HOME propio del proveedor de GitHub. Ahí vive la sesión de
    # `gh auth login`, preparada a mano por un administrador **en el servidor**.
    # La plataforma no ejecuta `gh auth login` por sí misma y no copia el HOME
    # del proceso servidor.
    delivery_gh_home: Path = Path("/opt/cmg-ai-factory/state/delivery-gh-home")

    # --- Revisor automático de Pull Requests (IA) ---------------------------

    # Interruptor de la revisión automática de Pull Requests con OpenAI. Por
    # defecto **desactivada**: la Entrega sigue abriendo el Pull Request igual,
    # pero no se genera ninguna revisión y no se llama a OpenAI. Es deliberado
    # — hablar con OpenAI exige una clave, y esa clave no debe hacer falta hasta
    # que un administrador decida activar la revisión.
    pr_review_enabled: bool = False

    # Clave de la API de OpenAI. SecretStr: no aparece en logs, en el repr de
    # Settings ni al serializar. Solo se lee una vez, al construir el
    # adaptador (`app/main.py`), y de ahí solo pasa a la cabecera
    # `Authorization` de la petición HTTPS a OpenAI.
    openai_api_key: SecretStr | None = None

    # Modelo usado para la revisión. Configurable porque el catálogo de
    # modelos de OpenAI cambia con el tiempo: no hay motivo para fijarlo en
    # código.
    openai_review_model: str = "gpt-4o-mini"

    # Clave de la API de Anthropic (Claude). SecretStr: no aparece en logs, en
    # el repr de Settings ni al serializar. Solo se lee al construir el
    # `AnthropicProvider` real desde el `ProviderResolver` (`app/main.py`), y de
    # ahí solo pasa al cliente del SDK. Sin declarar (`None`), el resolver monta
    # el stub de Anthropic: pedir ese proveedor arranca igual, pero completar con
    # él falla ruidosamente en lugar de fingir una respuesta.
    anthropic_api_key: SecretStr | None = None

    # Clave de la API de Google Gemini. Mismo patrón que `anthropic_api_key`:
    # respaldo de entorno si el panel no tiene credencial activa para el
    # proveedor `google_gemini`. Sin declarar, se usa el stub de Gemini.
    gemini_api_key: SecretStr | None = None

    # Clave de la API de Moonshot AI / Kimi (endpoint internacional). Mismo
    # patrón que `anthropic_api_key`: respaldo de entorno si el panel no tiene
    # credencial activa para el proveedor `moonshot_kimi`. Sin declarar, stub.
    kimi_api_key: SecretStr | None = None

    # Registro de revisiones de Pull Request. Mismo criterio que los demás
    # registros: lo crea el adaptador, con permisos 0700, la primera vez que
    # se guarda algo.
    pr_review_state_path: Path = Path("/opt/cmg-ai-factory/state/pr_reviews")

    # --- Proveedores de IA (administración) ---------------------------------
    #
    # Configuración de credenciales de proveedores de IA (OpenAI, Anthropic,
    # etc.), separada de todo lo anterior. Solo administración puede leer o
    # escribir esto (ver `Permission.MANAGE_AI_PROVIDERS`).

    # Registro de configuración (activado, URL base, modelo...). NUNCA
    # contiene credenciales: mismo criterio que los demás registros JSON, lo
    # crea el adaptador con permisos 0700 al primer guardado.
    ai_provider_state_path: Path = Path("/opt/cmg-ai-factory/state/ai_providers")

    # Cofre de credenciales, cifradas con `credentials_master_key`. Directorio
    # propio y separado del registro de configuración: son dos activos de
    # sensibilidad muy distinta, y separarlos permite, por ejemplo, hacer
    # backup de uno sin el otro.
    ai_provider_credentials_path: Path = Path("/opt/cmg-ai-factory/state/ai_provider_credentials")

    # Auditoría de cambios (quién, qué acción, cuándo). Nunca valores.
    ai_provider_audit_log_path: Path = Path("/opt/cmg-ai-factory/state/ai_provider_audit")

    # Auditoría de gobernanza de bloqueos (ADR 0016). Fichero JSONL append-only,
    # o la tabla `governance_audit` con `AFA_DATABASE_URL`.
    governance_audit_log_path: Path = Path("/opt/cmg-ai-factory/state/governance_audit")

    # --- Aprobación de un clic y autodespliegue (ADR 0017) ------------------

    # Registro de despliegues (uno por autodespliegue). JSON por defecto, o la
    # tabla `deploy_runs` con AFA_DATABASE_URL.
    deploy_state_path: Path = Path("/opt/cmg-ai-factory/state/deploys")

    # Método con que la fábrica fusiona un Pull Request al aprobarlo. La convención
    # de este repo son commits de merge; se puede cambiar a 'squash' o 'rebase'.
    delivery_merge_method: str = "merge"

    # Checkout de producción y binarios que usa el runner de despliegue. Rutas
    # absolutas y fijas: el despliegue nunca ejecuta un comando libre (ADR 0017).
    deploy_repo_path: Path = Path("/opt/cmg-ai-factory/platform")
    deploy_git_binary: str = "/usr/bin/git"
    deploy_uv_binary: str = "/home/aifactory/.local/bin/uv"
    deploy_npm_binary: str = "/home/aifactory/.nvm/versions/node/v24.18.0/bin/npm"
    deploy_default_branch: str = "main"

    # Privilegio mínimo: los reinicios y el arranque del propio proceso de
    # despliegue pasan por `sudo` con reglas de sudoers que solo permiten estos
    # comandos exactos (ver infra/afa-deploy.sudoers y el ADR 0017).
    deploy_sudo_binary: str = "/usr/bin/sudo"
    deploy_systemctl_binary: str = "/usr/bin/systemctl"
    deploy_service_units: list[str] = Field(default_factory=lambda: ["afa-backend", "afa-frontend"])
    deploy_trigger_unit: str = "afa-deploy.service"

    # Healthcheck tras desplegar: /health es público; /api/v1/status necesita una
    # API key, que el runner toma de AFA_API_KEYS (la primera declarada).
    deploy_health_urls: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:8000/health",
            "http://127.0.0.1:8000/api/v1/status",
        ]
    )

    # Clave maestra que cifra las credenciales de proveedores. SecretStr: no
    # aparece en logs, en el repr de Settings ni al serializar. Vive fuera del
    # repositorio, en la variable de entorno del servidor
    # (`AFA_CREDENTIALS_MASTER_KEY`), nunca en `config/` ni en `.env` versionado.
    #
    # Sin declarar, el cofre de credenciales queda **desactivado**: se puede
    # listar y consultar el estado de los proveedores (todos sin credencial),
    # pero guardar, rotar o probar una credencial responde 409, igual que el
    # adaptador de Claude sin su binario. Es deliberado — no tiene sentido
    # cifrar con una clave que no existe, y un cofre que funcionara sin clave
    # maestra no protegería nada.
    credentials_master_key: SecretStr | None = None

    @field_validator("credentials_master_key")
    @classmethod
    def _master_key_is_usable(cls, value: SecretStr | None) -> SecretStr | None:
        """La clave maestra se valida al arrancar, no al primer uso.

        Debe decodificar como `urlsafe_b64` a al menos 32 bytes (256 bits): el
        mismo umbral que usan las claves de Fernet/AES-256, generado con
        `secrets.token_urlsafe(32)` o equivalente. Una cadena corta escrita a
        mano no pasa esta comprobación.
        """
        if value is None:
            return None

        # Este validador de campo recibe la clave en claro como `input`: un
        # `raise ValueError` aquí la volcaría en `exc.errors()` / `exc.json()`.
        # Se construye el error con un `input` enmascarado, igual que el resto.
        raw = value.get_secret_value()
        try:
            decoded = base64.urlsafe_b64decode(raw.encode("ascii") + b"=" * (-len(raw) % 4))
        except (ValueError, binascii.Error):
            _raise_masked_config_error(
                "credentials_master_key",
                "AFA_CREDENTIALS_MASTER_KEY debe ser base64 URL-safe "
                "(por ejemplo, generada con secrets.token_urlsafe(32)).",
            )

        if len(decoded) < 32:
            _raise_masked_config_error(
                "credentials_master_key",
                "AFA_CREDENTIALS_MASTER_KEY debe decodificar a al menos 32 bytes.",
            )

        return value

    @property
    def claude_config_dir(self) -> Path:
        """Dónde vive la sesión OAuth de Claude Code.

        Derivado de `agent_home` y no configurable por separado: son dos rutas
        que solo tienen sentido juntas, y poder apuntarlas a sitios distintos
        únicamente permitiría equivocarse.
        """
        return self.agent_home / ".claude"

    # --- Creación de proyectos nuevos --------------------------------------
    #
    # Raíz donde se escribe el scaffold de un proyecto nuevo (uno por slug, en
    # su propio subdirectorio). Cae bajo AGENT_WRITABLE_ROOTS por defecto: no es
    # el checkout versionado de ningún proyecto existente.
    new_project_scaffold_root: Path = Path("/opt/cmg-ai-factory/projects")

    # Registro de creaciones (qué se generó, cuándo, por quién). Mismo criterio
    # que los demás: lo crea el adaptador, con permisos 0700, al primer guardado.
    project_creation_state_path: Path = Path("/opt/cmg-ai-factory/state/project_creations")

    # Propietario (organización o usuario) bajo el que se crean los repositorios
    # remotos de los proyectos nuevos. Configuración de solo lectura: la fábrica
    # NUNCA crea, modifica ni borra esto, solo lo lee. Sin declarar, la creación
    # de proyectos responde 409 al intentar crear un repositorio remoto — el
    # scaffold local no depende de esto y sigue disponible por separado.
    #
    # La credencial con la que se habla con GitHub es la MISMA sesión de `gh`
    # que usa la Entrega (`delivery_gh_binary_path`, `delivery_gh_home`,
    # `delivery_enabled`): no se declara una credencial nueva para esto.
    new_project_repo_owner: str | None = None

    @field_validator("new_project_repo_owner")
    @classmethod
    def _repo_owner_is_usable(cls, value: str | None) -> str | None:
        """Una cadena en blanco se trata como no declarada, igual que `database_url`."""
        if value is None:
            return None
        limpio = value.strip()
        return limpio or None

    # --- Persistencia (ADR 0012) --------------------------------------------
    #
    # URL de conexión a PostgreSQL. **Sin declarar (`None`), la fábrica usa los
    # adaptadores JSON de siempre** (ADR 0003): la base de datos es opcional y no
    # arranca ninguna conexión. Declarada, los cinco registros que hoy viven en
    # JSON (ejecuciones, agent runs, workspaces, proveedores de IA y su auditoría)
    # pasan a Postgres; el resto sigue en JSON.
    #
    # Es SecretStr: una URL de Postgres lleva la contraseña embebida, así que no
    # debe aparecer en logs, en el repr de Settings ni al serializar. Vive en la
    # variable de entorno del servidor, nunca en `config/` ni en `.env`
    # versionado. El esquema lo crea Alembic a mano (`alembic upgrade head`)
    # antes de arrancar; la aplicación NO crea tablas por sí sola.
    database_url: SecretStr | None = None

    @model_validator(mode="after")
    def _database_url_is_usable(self) -> Settings:
        """Valida el esquema al arrancar, **sin exponer el valor**.

        La URL lleva la contraseña embebida, así que no debe viajar en el error.
        No basta con que el campo sea `SecretStr`: si un validador lanza,
        pydantic guarda el `input` CRUDO (aquí, el dict del modelo con la URL en
        claro) y lo sirve por `str(exc)`, `exc.errors()` y `exc.json()` por igual.
        Por eso, ante un esquema inválido, el error se construye con un `input`
        enmascarado mediante `_raise_masked_config_error` en vez de dejar que
        pydantic lo arme a partir del valor.

        Una URL en blanco (`AFA_DATABASE_URL=`, por ejemplo un
        `${AFA_DATABASE_URL:-}` del compose sin valor) se trata como **no
        declarada**: la fábrica usa JSON en vez de impedir arrancar. El driver se
        normaliza a psycopg 3 al construir el motor (`infrastructure/db/engine.py`).
        """
        if self.database_url is None:
            return self

        raw = self.database_url.get_secret_value().strip()
        if not raw:
            self.database_url = None
            return self

        allowed = ("postgresql+psycopg://", "postgresql://", "postgres://")
        if not raw.startswith(allowed):
            _raise_masked_config_error(
                "database_url",
                "AFA_DATABASE_URL debe ser una URL de PostgreSQL "
                "(postgresql://... o postgresql+psycopg://...).",
            )

        return self

    # Orígenes permitidos por CORS en desarrollo.
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # AFA_API_KEYS, en JSON. Ver README.md y infra/.env.example.
    # Nunca se escribe una clave real en el repositorio.
    api_keys: list[ApiKeyEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _api_keys_are_usable(self) -> Settings:
        """Comprobaciones de arranque: si algo falla aquí, el proceso no levanta.

        Es un `model_validator`, así que su `input` es el dict entero del modelo
        —con las claves en claro—. Los errores se construyen enmascarados para
        que ninguna clave viaje por `str(exc)`, `exc.errors()` ni `exc.json()`.
        """
        if not self.api_keys:
            _raise_masked_config_error(
                "api_keys",
                "AFA_API_KEYS debe declarar al menos una API key: "
                "la API no puede arrancar sin identidades configuradas.",
            )

        principals = [entry.principal_id for entry in self.api_keys]
        if len(set(principals)) != len(principals):
            _raise_masked_config_error("api_keys", "Hay principal_id duplicados en AFA_API_KEYS.")

        secrets_used = [entry.key.get_secret_value() for entry in self.api_keys]
        if len(set(secrets_used)) != len(secrets_used):
            # No se indica cuál está repetida: eso filtraría información.
            _raise_masked_config_error("api_keys", "Hay API keys duplicadas en AFA_API_KEYS.")

        return self

    @model_validator(mode="after")
    def _delivery_is_usable(self) -> Settings:
        """Con la entrega activada, el binario de GitHub CLI debe estar declarado.

        Sin `AFA_DELIVERY_GH_BINARY_PATH` no hay forma de abrir un Pull Request, y
        un adaptador activado sin binario sería un fallo que solo se descubre al
        usarlo. Con la entrega desactivada (el valor por defecto) no se exige
        nada: ninguna credencial de GitHub hace falta hasta que un administrador
        decida activarla.
        """
        if self.delivery_enabled and self.delivery_gh_binary_path is None:
            # `model_validator`: su input es el dict del modelo, con las API keys
            # en claro. Se enmascara aunque este mensaje concreto no las nombre.
            _raise_masked_config_error(
                "delivery_gh_binary_path",
                "AFA_DELIVERY_ENABLED está activo pero no se ha declarado "
                "AFA_DELIVERY_GH_BINARY_PATH: no hay binario de GitHub CLI con el "
                "que abrir Pull Requests.",
            )
        return self

    @model_validator(mode="after")
    def _pr_review_is_usable(self) -> Settings:
        """Con la revisión activada, la clave de OpenAI debe estar declarada.

        Mismo criterio que `_delivery_is_usable`: sin `AFA_OPENAI_API_KEY` no
        hay forma de hablar con OpenAI, y un adaptador activado sin clave sería
        un fallo que solo se descubre al usarlo. Con la revisión desactivada
        (el valor por defecto) no se exige nada.
        """
        if self.pr_review_enabled and self.openai_api_key is None:
            # `model_validator`: su input es el dict del modelo, con las API keys
            # (y la URL de BD, si está) en claro. Se enmascara igual que el resto.
            _raise_masked_config_error(
                "openai_api_key",
                "AFA_PR_REVIEW_ENABLED está activo pero no se ha declarado "
                "AFA_OPENAI_API_KEY: no hay credencial con la que hablar con OpenAI.",
            )
        return self

    @field_validator("projects_config_path")
    @classmethod
    def _config_file_must_exist(cls, value: Path) -> Path:
        if not value.is_file():
            raise ValueError(f"No se encuentra el fichero de proyectos: {value}")
        return value

    @field_validator("pipeline_max_repairs")
    @classmethod
    def _repairs_within_bounds(cls, value: int) -> int:
        """Acota el bucle de corrección a [0, 5] (ADR 0015).

        `0` lo desactiva; más de 5 rondas deja de ser autocorrección y se vuelve
        un bucle de coste sin freno. El techo es duro a propósito.
        """
        if not 0 <= value <= 5:
            raise ValueError("AFA_PIPELINE_MAX_REPAIRS debe estar entre 0 y 5.")
        return value

    @field_validator("max_design_rounds")
    @classmethod
    def _design_rounds_within_bounds(cls, value: int) -> int:
        """Acota las rondas de diseño a [0, 5] (ADR 0019). El techo es duro."""
        if not 0 <= value <= 5:
            raise ValueError("AFA_MAX_DESIGN_ROUNDS debe estar entre 0 y 5.")
        return value

    @field_validator("research_max_queries")
    @classmethod
    def _research_queries_within_bounds(cls, value: int) -> int:
        """Acota las búsquedas por informe a [1, 20] (ADR 0020). Techo duro."""
        if not 1 <= value <= 20:
            raise ValueError("AFA_RESEARCH_MAX_QUERIES debe estar entre 1 y 20.")
        return value

    @field_validator("max_research_rounds")
    @classmethod
    def _research_rounds_within_bounds(cls, value: int) -> int:
        """Acota las rondas de investigación a [0, 5] (ADR 0020). Techo duro."""
        if not 0 <= value <= 5:
            raise ValueError("AFA_MAX_RESEARCH_ROUNDS debe estar entre 0 y 5.")
        return value

    @field_validator("research_search_timeout_seconds")
    @classmethod
    def _research_timeout_within_bounds(cls, value: int) -> int:
        """El timeout de una búsqueda web va de 1 a 60 segundos (ADR 0020)."""
        if not 1 <= value <= 60:
            raise ValueError("AFA_RESEARCH_SEARCH_TIMEOUT_SECONDS debe estar entre 1 y 60.")
        return value

    @field_validator("command_runner_path")
    @classmethod
    def _runner_path_is_usable(cls, value: str) -> str:
        return _validated_path(value, "AFA_COMMAND_RUNNER_PATH")

    @field_validator("agent_runner_path")
    @classmethod
    def _agent_path_is_usable(cls, value: str) -> str:
        """El PATH del agente se valida igual que el de los comandos.

        Es un ajuste aparte y no una reutilización del anterior porque son dos
        decisiones distintas: el Command Runner necesita encontrar `uv` y `npm`,
        y el agente no necesita encontrar nada —su binario llega como ruta
        absoluta—. Mantenerlos separados permite dejar este mucho más estrecho.
        """
        return _validated_path(value, "AFA_AGENT_RUNNER_PATH")

    @field_validator("claude_binary_path")
    @classmethod
    def _claude_binary_is_usable(cls, value: Path | None) -> Path | None:
        """El binario del agente se valida al arrancar, no al usarse.

        Sin declarar (`None`) el adaptador queda **desactivado**: la aplicación
        arranca y el endpoint responde 409. Es deliberado — obligar a declararlo
        impediría arrancar en cualquier máquina sin Claude Code instalado, y un
        adaptador desactivado es un fallo mucho más seguro que uno que resuelve
        el binario en tiempo de ejecución.

        Declarado, se comprueba entero aquí: si algo falla, el proceso no levanta.
        """
        if value is None:
            return None

        if not value.is_absolute():
            raise ValueError("AFA_CLAUDE_BINARY_PATH debe ser una ruta absoluta.")

        if not value.is_file():
            raise ValueError(f"AFA_CLAUDE_BINARY_PATH no apunta a un fichero: {value}")

        if not os.access(value, os.X_OK):
            raise ValueError(f"AFA_CLAUDE_BINARY_PATH no es ejecutable: {value}")

        # El destino real, resueltos los enlaces simbólicos. Un enlace que
        # apuntara a un directorio donde los agentes escriben convertiría
        # cualquier fichero que dejaran ahí en el binario que se ejecuta.
        destino = value.resolve(strict=False)
        if _is_agent_writable(str(destino)):
            raise ValueError(
                "AFA_CLAUDE_BINARY_PATH apunta (directamente o por enlace "
                "simbólico) a un directorio donde los agentes escriben."
            )

        return value

    @field_validator("delivery_git_runner_path")
    @classmethod
    def _delivery_git_path_is_usable(cls, value: str) -> str:
        """Mismo criterio que los demás PATH declarados (ver `_validated_path`)."""
        return _validated_path(value, "AFA_DELIVERY_GIT_RUNNER_PATH")

    @field_validator("delivery_gh_binary_path")
    @classmethod
    def _delivery_gh_binary_is_usable(cls, value: Path | None) -> Path | None:
        """El binario de GitHub CLI se valida al arrancar, igual que Claude Code.

        Sin declarar (`None`), la entrega no puede activarse (ver
        `_delivery_is_usable`). Declarado, se comprueba entero aquí: ruta
        absoluta, existente, ejecutable y fuera de cualquier directorio donde
        escriben los agentes — un enlace simbólico hacia ahí convertiría un
        fichero dejado por un agente en el binario que se ejecuta.
        """
        if value is None:
            return None

        if not value.is_absolute():
            raise ValueError("AFA_DELIVERY_GH_BINARY_PATH debe ser una ruta absoluta.")

        if not value.is_file():
            raise ValueError(f"AFA_DELIVERY_GH_BINARY_PATH no apunta a un fichero: {value}")

        if not os.access(value, os.X_OK):
            raise ValueError(f"AFA_DELIVERY_GH_BINARY_PATH no es ejecutable: {value}")

        destino = value.resolve(strict=False)
        if _is_agent_writable(str(destino)):
            raise ValueError(
                "AFA_DELIVERY_GH_BINARY_PATH apunta (directamente o por enlace "
                "simbólico) a un directorio donde los agentes escriben."
            )

        return value

    @field_validator("pipeline_agent_timeout_seconds")
    @classmethod
    def _pipeline_agent_timeout_is_sane(cls, value: int) -> int:
        """Plazo de las rondas del pipeline: positivo y con su propio techo.

        Aquí no hay petición HTTP esperando (el pipeline corre en segundo
        plano), así que el techo es más alto que el del camino síncrono; pero
        sigue habiendo techo: una ronda de más de una hora es una tarea que
        hay que trocear, no un plazo que subir.
        """
        if value <= 0:
            raise ValueError("AFA_PIPELINE_AGENT_TIMEOUT_SECONDS debe ser positivo.")
        if value > MAX_PIPELINE_AGENT_TIMEOUT_SECONDS:
            raise ValueError(
                "AFA_PIPELINE_AGENT_TIMEOUT_SECONDS no puede superar "
                f"{MAX_PIPELINE_AGENT_TIMEOUT_SECONDS} segundos."
            )
        return value

    @field_validator("agent_timeout_seconds")
    @classmethod
    def _agent_timeout_is_sane(cls, value: int) -> int:
        """Plazo del agente: positivo y con techo duro.

        El techo no es una preferencia: la petición HTTP se mantiene abierta todo
        ese tiempo, y por encima de quince minutos deja de ser razonable pedirle
        eso a un cliente o a un proxy.
        """
        if value <= 0:
            raise ValueError("AFA_AGENT_TIMEOUT_SECONDS debe ser positivo.")
        if value > MAX_AGENT_TIMEOUT_SECONDS:
            raise ValueError(
                f"AFA_AGENT_TIMEOUT_SECONDS no puede superar {MAX_AGENT_TIMEOUT_SECONDS} segundos."
            )
        return value

    @field_validator("agent_max_budget_usd")
    @classmethod
    def _agent_budget_is_sane(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("AFA_AGENT_MAX_BUDGET_USD debe ser positivo.")
        return value

    @field_validator("background_max_workers")
    @classmethod
    def _background_workers_is_sane(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("AFA_BACKGROUND_MAX_WORKERS debe ser positivo.")
        return value


def _validated_path(value: str, variable: str) -> str:
    """Valida un PATH de proceso hijo. Compartido por los dos ajustes que lo usan.

    Un directorio relativo en el PATH se resolvería contra el directorio de
    trabajo del proceso —es decir, contra un workspace donde un agente puede
    haber escrito— y convertiría cualquier fichero ejecutable de ese directorio
    en un binario candidato. Se rechaza al arrancar.

    `variable` es el nombre del ajuste, solo para que el mensaje de error diga
    cuál de los dos hay que corregir.
    """
    entradas = [entrada for entrada in value.split(":") if entrada]
    if not entradas:
        raise ValueError(f"{variable} no puede estar vacío.")

    # El directorio actual va antes que la comprobación genérica: también es una
    # ruta relativa, pero decir "no puede incluir el directorio actual" es más
    # útil que "hay una entrada relativa", y es el caso peligroso por excelencia
    # — se resolvería contra el workspace.
    if "." in entradas:
        raise ValueError(f"{variable} no puede incluir el directorio actual.")

    relativas = [entrada for entrada in entradas if not Path(entrada).is_absolute()]
    if relativas:
        raise ValueError(
            f"{variable} solo admite directorios absolutos; "
            f"hay {len(relativas)} entrada(s) relativa(s)."
        )

    # Los comodines no los expande nadie: el PATH no pasa por una shell, así que
    # '/opt/*/bin' sería un directorio con un asterisco en el nombre. Se rechaza
    # porque quien lo escribe cree que hace otra cosa, y confiar en un PATH que
    # no significa lo que parece es peor que no tenerlo.
    with_wildcards = [e for e in entradas if any(c in e for c in "*?[]")]
    if with_wildcards:
        raise ValueError(
            f"{variable} no admite comodines: el PATH no pasa por una shell y no se expanden."
        )

    # Un directorio donde un agente puede escribir es un directorio donde puede
    # dejar un binario con el nombre de una herramienta legítima.
    inseguros = [e for e in entradas if _is_agent_writable(e)]
    if inseguros:
        raise ValueError(
            f"{variable} incluye directorios donde los agentes escriben "
            "(workspaces o repositorios de proyecto). Un binario dejado ahí "
            "suplantaría a una herramienta legítima."
        )

    # Un duplicado no rompe la búsqueda, pero delata que la lista se ha editado a
    # ciegas — y la lista es justo lo que debería revisarse entera.
    if len(set(entradas)) != len(entradas):
        raise ValueError(f"{variable} repite algún directorio.")

    return ":".join(entradas)


def load_settings() -> Settings:
    """Construye los ajustes. Lanza ValidationError si la configuración es inválida."""
    return Settings()
