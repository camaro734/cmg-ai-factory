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
from app.infrastructure.ai_providers.cached_model_catalog import CachedProviderModelCatalog
from app.infrastructure.ai_providers.http_connection_tester import HttpConnectionTester
from app.infrastructure.ai_providers.http_model_catalog import HttpProviderModelCatalog
from app.infrastructure.auth.api_key_authenticator import ApiKeyAuthenticator
from app.infrastructure.config_files.yaml_agent_catalog import YamlAgentCatalog
from app.infrastructure.config_files.yaml_project_catalog import YamlProjectCatalog
from app.infrastructure.docs.local_project_docs_reader import LocalProjectDocsReader
from app.infrastructure.git.git_publisher import LocalGitPublisher
from app.infrastructure.git.github_cli_provider import GitHubCliProvider
from app.infrastructure.git.local_pull_request_diff_reader import LocalPullRequestDiffReader
from app.infrastructure.git.local_repository_inspector import LocalRepositoryInspector
from app.infrastructure.git.local_workspace_change_inspector import (
    LocalWorkspaceChangeInspector,
)
from app.infrastructure.git.local_workspace_diff_reader import LocalWorkspaceDiffReader
from app.infrastructure.git.local_workspace_git import LocalWorkspaceGit
from app.infrastructure.git.stubs import GitHubProviderStub, GitPublisherStub
from app.infrastructure.llm.resolver import build_provider_resolver
from app.infrastructure.llm.role_agent_factory import build_role_agents
from app.infrastructure.process.claude_code_executor import ClaudeCodeExecutor
from app.infrastructure.process.sandboxed_command_executor import SandboxedCommandExecutor
from app.infrastructure.process.thread_background_runner import ThreadBackgroundRunner
from app.infrastructure.scaffold.local_project_scaffolder import LocalProjectScaffolder
from app.infrastructure.search.brave_search import LazyResolvedWebSearch
from app.infrastructure.security.master_key import decode_master_key
from app.infrastructure.state.backends import build_state_backends
from app.infrastructure.state.disabled_credential_vault import DisabledCredentialVault
from app.infrastructure.state.encrypted_file_credential_vault import EncryptedFileCredentialVault
from app.infrastructure.state.file_command_lock import FileCommandLock
from app.infrastructure.state.file_report_store import FileReportStore
from app.infrastructure.state.file_team_overrides import FileTeamOverrides
from app.infrastructure.state.in_memory_delivery_progress import InMemoryDeliveryProgress
from app.infrastructure.state.json_command_run_registry import JsonCommandRunRegistry
from app.infrastructure.state.json_delivery_registry import JsonDeliveryRegistry
from app.infrastructure.state.json_pr_review_registry import JsonPullRequestReviewRegistry
from app.infrastructure.state.json_project_creation_registry import JsonProjectCreationRegistry

logger = get_logger(__name__)

# Métodos admitidos por CORS. Enumerados a propósito, nunca "*": PUT y PATCH no
# existen en esta API, y si algún día existieran deben añadirse aquí a mano.
ALLOWED_CORS_METHODS = ["GET", "POST", "DELETE", "OPTIONS"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    engine = app.state.db_engine

    # Con persistencia Postgres, comprobar PRONTO que la base de datos está lista
    # (conecta y tiene esquema) antes de servir nada. Sin esto, un despliegue mal
    # configurado —credenciales que no coinciden en AFA_DATABASE_URL, o esquema
    # sin aplicar— arranca "bien" y cada lectura de un registro Postgres devuelve
    # un 500 opaco; aquí se falla al arrancar con un mensaje accionable (ADR 0012).
    # El import es perezoso: con adaptadores JSON, `engine` es None y SQLAlchemy ni
    # se importa, igual que en `build_state_backends`.
    if engine is not None:
        from app.core.config import REPO_ROOT
        from app.infrastructure.db.base import Base
        from app.infrastructure.db.readiness import local_migration_heads, verify_database_ready

        # También la revisión de Alembic: una migración sin aplicar tras un
        # cambio de rama a mano aborta aquí con el comando exacto, no con un
        # UndefinedColumn críptico en la primera consulta (incidencia 2026-08-06).
        verify_database_ready(
            engine,
            frozenset(Base.metadata.tables),
            expected_heads=local_migration_heads(REPO_ROOT / "backend" / "alembic"),
        )

    # Reconciliación de pipelines interrumpidos (ADR 0014). Un proceso nuevo
    # significa que cualquier pipeline que figurara en curso murió con el anterior:
    # su hilo no sobrevive. Se deja la ejecución en `failed` limpio, con la última
    # fase completada consultable. No se reanuda: la reanudación segura no es viable
    # con este diseño (ver ADR 0014). La plataforma escucha solo en 127.0.0.1 y un
    # bloqueo global impide más de un pipeline a la vez, así que al arrancar no hay
    # ninguno vivo al que este barrido pudiera pisar.
    from datetime import UTC, datetime

    from app.application.use_cases.pipeline_commands import reconcile_interrupted_pipelines

    reconcile_interrupted_pipelines(
        app.state.execution_registry, app.state.pipeline_registry, datetime.now(UTC)
    )

    logger.info(
        "aplicacion_iniciada",
        environment=settings.environment,
        projects=len(app.state.project_catalog.list_all()),
        config_path=str(settings.projects_config_path),
        # Solo el número de identidades configuradas: nada de las claves.
        principals=len(settings.api_keys),
        persistence="postgres" if app.state.db_engine is not None else "json",
    )
    yield
    # Cierra el pool de conexiones si se usó base de datos (ADR 0012). Con los
    # adaptadores JSON, `engine` es None y no hay nada que cerrar.
    if engine is not None:
        engine.dispose()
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
    app.state.workspace_git = LocalWorkspaceGit()
    # Creación de proyectos nuevos desde cero (scaffold, ADR sin número propio:
    # ver docs de `app/domain/entities/project_scaffold.py`). No depende del
    # backend de persistencia (JSON/Postgres) que elige `build_state_backends`.
    app.state.project_scaffolder = LocalProjectScaffolder(settings.new_project_scaffold_root)
    app.state.project_creation_registry = JsonProjectCreationRegistry(
        settings.project_creation_state_path
    )

    # Selección del backend de persistencia (ADR 0012). Sin `AFA_DATABASE_URL`,
    # los cinco registros que pueden vivir en base de datos usan los adaptadores
    # JSON de siempre (ADR 0003); declarada, pasan a PostgreSQL. Construirlos no
    # toca disco ni red: los JSON crean su directorio al primer guardado y el
    # motor de SQLAlchemy abre conexión al primer uso.
    state_backends = build_state_backends(settings)
    app.state.db_engine = state_backends.engine
    app.state.workspace_registry = state_backends.workspace_registry
    app.state.execution_registry = state_backends.execution_registry
    app.state.agent_run_registry = state_backends.agent_run_registry
    app.state.pipeline_registry = state_backends.pipeline_registry
    app.state.ai_provider_registry = state_backends.ai_provider_registry
    app.state.ai_provider_audit_log = state_backends.ai_provider_audit_log
    app.state.governance_audit_log = state_backends.governance_audit_log
    app.state.deploy_registry = state_backends.deploy_registry

    app.state.command_run_registry = JsonCommandRunRegistry(settings.command_run_state_path)
    app.state.command_lock = FileCommandLock(settings.command_lock_path)
    # El entorno del ejecutor sale de la configuración validada, nunca del
    # entorno de este proceso: ver ADR 0009.
    app.state.command_executor = SandboxedCommandExecutor(
        path=settings.command_runner_path,
        home=settings.command_runner_home,
    )
    # Claude Code Adapter (ADR 0010). El registro y el inspector se construyen
    # siempre; el ejecutor también, porque construirlo no toca el disco ni
    # comprueba nada. Lo que decide si el adaptador está operativo es
    # `claude_binary_path`: sin él, la dependencia responde 409 y no se llega a
    # lanzar nada. Ninguna credencial pasa por aquí.
    # `agent_run_registry` ya se seleccionó arriba (JSON o Postgres) según
    # `AFA_DATABASE_URL`; aquí solo se monta el inspector de cambios, que es de
    # solo lectura sobre el workspace y no depende del backend de persistencia.
    app.state.workspace_change_inspector = LocalWorkspaceChangeInspector()
    app.state.agent_executor = ClaudeCodeExecutor(
        path=settings.agent_runner_path,
        home=settings.agent_home,
        config_dir=settings.claude_config_dir,
    )
    # Fase 1 de ejecuciones en segundo plano. El runner de hilos se construye
    # siempre —no toca el disco ni exige nada—; lo que decide si se llega a usar
    # es `background_execution_enabled` (ver `get_run_claude_agent_in_background`).
    # El registro de entregas y el progreso en curso también se montan siempre:
    # sin entregas activadas, simplemente no se guarda nada en ellos.
    app.state.background_runner = ThreadBackgroundRunner(
        max_workers=settings.background_max_workers
    )
    app.state.delivery_registry = JsonDeliveryRegistry(settings.delivery_state_path)
    app.state.delivery_progress = InMemoryDeliveryProgress()
    # Pipeline del ciclo de vida completo (ADR 0014). El registro ya se seleccionó
    # arriba (JSON o Postgres, según `AFA_DATABASE_URL`). El lector de diff del
    # workspace y el almacén de informes se construyen siempre —ninguno toca la red
    # ni exige una credencial, y crean su directorio al primer uso—: lo que decide
    # si el pipeline puede operar son el binario de Claude y el interruptor de
    # background (ver `get_run_pipeline`).
    app.state.workspace_diff_reader = LocalWorkspaceDiffReader()
    app.state.report_store = FileReportStore(settings.reports_path)
    # Entrega / Pull Request (ADR 0011). Con `delivery_enabled` desactivado (el
    # valor por defecto) se montan los STUBS: no hay integración real, ninguna
    # credencial de GitHub hace falta y el endpoint responde 409 antes de
    # invocar nada (ver `get_publish_execution`). Solo con la entrega activada
    # se construyen los adaptadores reales, y solo entonces con las rutas que un
    # administrador preparó en el servidor (`delivery_git_home`,
    # `delivery_gh_binary_path`, `delivery_gh_home`) — nunca con el entorno de
    # este proceso.
    if settings.delivery_enabled:
        app.state.git_publisher = LocalGitPublisher(
            home=settings.delivery_git_home,
            path=settings.delivery_git_runner_path,
        )
        assert settings.delivery_gh_binary_path is not None  # comprobado en Settings
        app.state.git_provider = GitHubCliProvider(
            binary_path=settings.delivery_gh_binary_path,
            home=settings.delivery_gh_home,
            path=settings.delivery_git_runner_path,
        )
    else:
        app.state.git_publisher = GitPublisherStub()
        app.state.git_provider = GitHubProviderStub()

    # Revisor automático de Pull Requests (IA). El registro y el lector de
    # diff se construyen siempre —ninguno de los dos toca la red ni exige una
    # credencial—; lo que decide si se llega a llamar a OpenAI es
    # `pr_review_enabled`. Desactivado (el valor por defecto), se monta el
    # STUB: la Entrega sigue abriendo el Pull Request igual, solo que no se
    # genera ninguna revisión (ver `PublishExecution`).
    app.state.pr_review_registry = JsonPullRequestReviewRegistry(settings.pr_review_state_path)
    app.state.pr_diff_reader = LocalPullRequestDiffReader()
    # Proveedores de IA (administración). El registro y la auditoría se
    # construyen siempre —ninguno de los dos toca la red ni exige una clave—;
    # el cofre de credenciales solo se activa con AFA_CREDENTIALS_MASTER_KEY
    # declarada. Sin ella se monta el STUB: se puede consultar el estado (todos
    # sin credencial) pero guardar/rotar/probar responde 409.
    # `ai_provider_registry` y `ai_provider_audit_log` ya se seleccionaron arriba
    # (JSON o Postgres) según `AFA_DATABASE_URL`. El probador de conexión y el
    # cofre de credenciales son independientes del backend de persistencia: el
    # cofre siempre cifra en ficheros, nunca en base de datos (ver ADR 0012).
    app.state.ai_provider_connection_tester = HttpConnectionTester()
    # Selector de modelos vivo (ADR 0018). Lista los modelos de un proveedor
    # llamando a su API real con la credencial del cofre, con una caché en memoria
    # de unos minutos para no golpear las APIs en cada apertura del selector.
    # Construirlo no toca la red: la primera llamada la dispara el endpoint.
    app.state.provider_model_catalog = CachedProviderModelCatalog(HttpProviderModelCatalog())
    if settings.credentials_master_key is not None:
        app.state.credential_vault = EncryptedFileCredentialVault(
            settings.ai_provider_credentials_path,
            master_key=decode_master_key(settings.credentials_master_key),
        )
    else:
        app.state.credential_vault = DisabledCredentialVault()

    # Resolución de proveedores de LLM por nombre. La credencial se resuelve de
    # forma PEREZOSA con precedencia panel → entorno → stub: la vía normal es el
    # cofre gestionado desde el panel de administración (registry + vault), y
    # `AFA_*_API_KEY` queda como respaldo/bootstrap. Se monta DESPUÉS del cofre y
    # del registro porque los consulta en cada uso; construirlo no toca la red.
    app.state.llm_resolver = build_provider_resolver(
        settings,
        registry=app.state.ai_provider_registry,
        vault=app.state.credential_vault,
    )
    # La revisión automática de Pull Requests habla con OpenAI. Guarda el PROXY
    # perezoso del resolver, no un adaptador ya construido: así, activar o rotar
    # la clave de OpenAI desde el panel surte efecto sin reiniciar. Sin credencial
    # (ni panel ni entorno), el proxy resuelve al stub, que falla ruidosamente.
    app.state.llm_provider = app.state.llm_resolver.resolve("openai")

    # Búsqueda web del Investigador (ADR 0020). Mismo patrón perezoso que los
    # proveedores de LLM: la credencial de Brave Search se re-lee del cofre en
    # cada búsqueda, así que darla de alta o rotarla desde el panel surte efecto
    # sin reiniciar. Sin credencial, el Investigador degrada a conocimiento del
    # modelo y lo declara en su informe. El lector de documentación interna es de
    # solo lectura sobre el repositorio del proyecto.
    app.state.web_search = LazyResolvedWebSearch(
        registry=app.state.ai_provider_registry,
        vault=app.state.credential_vault,
        timeout_seconds=settings.research_search_timeout_seconds,
    )
    app.state.project_docs_reader = LocalProjectDocsReader()

    # Catálogo de agentes de rol (ADR 0013). Se valida al arrancar: un agent.yaml
    # o un prompt.md inválido impide construir la aplicación. Los agentes sobre
    # LLM (CTO, seguridad, revisor, diseñador, investigador) se cablean con el
    # mismo resolver perezoso, así que activar o rotar la clave desde el panel
    # les surte efecto sin reiniciar. developer y qa quedan en el catálogo como
    # metadatos: su ejecución real es el Claude Code Adapter, no un LLMProvider.
    # Las reasignaciones del panel viven fuera del árbol desplegable (ADR 0021)
    # y se aplican por encima de los agent.yaml en cada recarga del catálogo.
    app.state.team_overrides = FileTeamOverrides(settings.team_overrides_path)
    app.state.agent_catalog = YamlAgentCatalog(
        settings.agents_config_dir, overrides_source=app.state.team_overrides.load
    )
    app.state.role_agents = build_role_agents(
        app.state.agent_catalog,
        app.state.llm_resolver,
        web_search=app.state.web_search,
        research_max_queries=settings.research_max_queries,
    )

    # En desarrollo el frontend corre en otro origen; se restringe por configuración.
    #
    # Los métodos se enumeran uno a uno, nunca "*": la lista es exactamente la
    # que necesita la API de hoy (workspaces añade POST y DELETE; OPTIONS es el
    # preflight). Un método nuevo exige tocar esta línea, y eso se ve en el diff.
    #
    # Esto NO amplía los orígenes ni expone la plataforma: sigue escuchando solo
    # en 127.0.0.1 (ADR 0002, pendiente de TLS y rate limiting).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=ALLOWED_CORS_METHODS,
        allow_headers=["*"],
    )

    register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(api_v1_router)
    return app


# No se instancia la aplicación al importar el módulo: eso obligaría a tener una
# configuración válida solo para importarlo (herramientas, linters, tests).
# Se arranca con `uvicorn app.main:create_app --factory`.
