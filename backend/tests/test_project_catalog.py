"""Tests del catálogo de proyectos.

Un catálogo inválido debe impedir el arranque. Ningún test toca los
repositorios reales de ERP ni de telemetría: solo se escribe YAML en tmp_path.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core.exceptions import ConfigurationError
from app.domain.entities.project_capabilities import Capability
from app.domain.entities.project_command import CommandName
from app.domain.entities.project_key import ProjectKey
from app.infrastructure.config_files.yaml_project_catalog import YamlProjectCatalog

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOGO_REAL = REPO_ROOT / "config" / "projects.yaml"

BASE: dict[str, Any] = {
    "version": 1,
    "projects": {
        "factory": {
            "name": "CMG AI Factory",
            "local_path": "/opt/cmg-ai-factory/platform",
            "workspace_path": "/opt/cmg-ai-factory/workspaces/factory",
            "repository": "git@github-platform:camaro734/cmg-ai-factory.git",
            "default_branch": "main",
            "production_access": False,
            "languages": ["python"],
            "frameworks": ["fastapi"],
            "uses_docker": True,
            "toolchain": {"package_managers": ["uv"], "test_framework": "pytest"},
            "allowed_commands": {"test": {"workdir": "backend", "argv": ["pytest", "-q"]}},
            "capabilities": ["read", "create_workspace", "modify_code", "run_tests"],
            "preferred_agents": [
                {"role": "developer", "provider": "anthropic", "model": "claude-sonnet-5"}
            ],
        }
    },
}


def _write(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "projects.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _catalog(tmp_path: Path, mutate: Any = None) -> YamlProjectCatalog:
    data = copy.deepcopy(BASE)
    if mutate is not None:
        mutate(data["projects"]["factory"], data)
    return YamlProjectCatalog(_write(tmp_path, data))


# --- Catálogo real ---------------------------------------------------------


def test_el_catalogo_real_es_valido() -> None:
    catalog = YamlProjectCatalog(CATALOGO_REAL)

    keys = {project.key for project in catalog.list_all()}
    assert keys == set(ProjectKey)


def test_el_erp_no_declara_run_tests_porque_no_tiene_pruebas() -> None:
    """El ERP no tiene suite de pruebas: el catálogo debe reflejarlo."""
    erp = YamlProjectCatalog(CATALOGO_REAL).get(ProjectKey.ERP)

    assert erp is not None
    assert not erp.commands.has(CommandName.TEST)
    assert not erp.capabilities.has(Capability.RUN_TESTS)
    assert erp.toolchain.test_framework is None


def test_ningun_proyecto_real_declara_acceso_a_produccion() -> None:
    for project in YamlProjectCatalog(CATALOGO_REAL).list_all():
        assert project.production_access is False


# --- El catálogo es la única puerta de entrada ----------------------------

ADAPTADOR = "app/infrastructure/config_files/yaml_project_catalog.py"

# El catálogo de agentes es el segundo —y único otro— lector de YAML autorizado:
# es la fuente de verdad de agents/<rol>/agent.yaml, igual que el de proyectos lo
# es de config/projects.yaml (ADR 0013). Nadie más importa yaml.
ADAPTADOR_AGENTES = "app/infrastructure/config_files/yaml_agent_catalog.py"

IMPORTADORES_YAML_AUTORIZADOS = sorted((ADAPTADOR, ADAPTADOR_AGENTES))

# Lista explícita de adaptadores AUTORIZADOS a leer ficheros del disco, con el
# motivo de cada uno. Cualquier otro módulo que empiece a hacer E/S rompe la
# suite, aunque sea infraestructura y aunque parezca inocuo.
#
# NO AÑADAS ENTRADAS sin aprobación: el valor del test está en que sean pocas y
# se justifiquen una a una. Añadir una línea aquí es una decisión de diseño
# revisable en el diff, no un trámite para que pasen los tests.
ADAPTADORES_AUTORIZADOS_A_LEER_FICHEROS: dict[str, str] = {
    "app/infrastructure/llm/openai_provider.py": (
        "Cliente OpenAI: lee la respuesta HTTP del proveedor para generar la revisión."
    ),
    "app/infrastructure/llm/gemini_provider.py": (
        "Cliente Google Gemini: lee la respuesta HTTP de la API Generative Language "
        "para generar completions. Usa urllib.request.urlopen (red, no disco)."
    ),
    "app/infrastructure/llm/kimi_provider.py": (
        "Cliente Kimi (Moonshot AI): lee la respuesta HTTP del endpoint compatible "
        "OpenAI para generar completions. Usa urllib.request.urlopen (red, no disco)."
    ),
    "app/infrastructure/state/json_pr_review_registry.py": (
        "Registro de revisiones de Pull Request: lee y escribe su estado en JSON."
    ),
    "app/infrastructure/ai_providers/http_connection_tester.py": (
        "Prueba de conexión de proveedores: lee exclusivamente la respuesta HTTP "
        "remota y no accede a ficheros del proyecto ni a credenciales persistidas."
    ),
    "app/infrastructure/state/encrypted_file_credential_vault.py": (
        "Bóveda cifrada de credenciales: lee y sustituye únicamente registros "
        "cifrados de proveedores, fuera del repositorio."
    ),
    "app/infrastructure/state/json_ai_provider_audit_log.py": (
        "Auditoría de proveedores: lee y escribe eventos administrativos sin "
        "guardar credenciales ni otros valores sensibles."
    ),
    "app/infrastructure/state/json_ai_provider_registry.py": (
        "Registro de proveedores: lee y escribe configuración no secreta en JSON."
    ),
    "app/infrastructure/state/json_governance_audit_log.py": (
        "Auditoría de gobernanza (ADR 0016): lee y escribe eventos de resolución "
        "de bloqueos sin guardar la petición cruda ni ningún secreto."
    ),
    "app/infrastructure/state/file_team_overrides.py": (
        "Reasignaciones de la plantilla de equipo (ADR 0021): lee y escribe un "
        "único fichero JSON en state/, fuera del árbol desplegable, precisamente "
        "para que la interfaz de equipo no escriba nunca dentro del repositorio."
    ),
    "app/infrastructure/state/json_deploy_registry.py": (
        "Registro de despliegues (ADR 0017): lee y escribe el estado del "
        "autodespliegue (fases, log redactado), sin secretos."
    ),
    "app/infrastructure/deploy/adapters.py": (
        "Adaptadores del autodespliegue (ADR 0017): lanzan git/uv/alembic/npm y "
        "consultan el healthcheck HTTP; corren en el proceso afa-deploy, no en el "
        "backend. Con argv fijo y salida redactada."
    ),
    "app/infrastructure/search/brave_search.py": (
        "Buscador web del Investigador (ADR 0020): lee exclusivamente la "
        "respuesta HTTP de la API de Brave Search (red, no disco). La credencial "
        "sale del cofre del panel y nunca se registra."
    ),
    "app/infrastructure/docs/local_project_docs_reader.py": (
        "Lector de documentación interna del Investigador (ADR 0020): lee, solo "
        "lectura y acotado, README y docs/*.md del repositorio del proyecto, por "
        "el puerto ProjectDocsReader. Jamás escribe."
    ),
    ADAPTADOR: "Catálogo de proyectos: lee config/projects.yaml (ADR 0006).",
    ADAPTADOR_AGENTES: (
        "Catálogo de agentes: lee agents/<rol>/agent.yaml y agents/<rol>/prompt.md "
        "(ADR 0013). Es la única puerta a la definición declarativa de los agentes."
    ),
    "app/infrastructure/state/json_workspace_registry.py": (
        "Registro de workspaces: lee y escribe su estado en JSON (ADR 0007). "
        "No lee el catálogo, y por eso NO puede importar yaml."
    ),
    "app/infrastructure/state/json_execution_registry.py": (
        "Registro de ejecuciones: lee y escribe su estado en JSON (ADR 0008). "
        "No lee el catálogo ni el registro de workspaces, y no importa yaml."
    ),
    "app/infrastructure/state/json_command_run_registry.py": (
        "Registro de ejecuciones de comando: lee y escribe su estado en JSON "
        "(ADR 0009). No lee el catálogo ni ningún otro registro, y no importa yaml."
    ),
    "app/infrastructure/state/file_command_lock.py": (
        "Bloqueo por ejecución: crea y borra un fichero de bloqueo con O_EXCL "
        "(ADR 0009). No lee ningún otro fichero, y no importa yaml."
    ),
    "app/infrastructure/process/sandboxed_command_executor.py": (
        "Ejecutor de comandos del catálogo (ADR 0009): abre ficheros temporales "
        "para acotar stdout y stderr sin cargarlos en memoria. Es el ÚNICO "
        "módulo que lanza procesos, y no lee ningún fichero del proyecto."
    ),
    "app/infrastructure/state/json_agent_run_registry.py": (
        "Registro de ejecuciones de agente: lee y escribe su estado en JSON "
        "(ADR 0010). No lee el catálogo ni ningún otro registro, y no importa yaml."
    ),
    "app/infrastructure/state/json_delivery_registry.py": (
        "Registro de entregas: lee y escribe su estado en JSON para permitir "
        "seguimiento, recuperación y reintento sin volver a ejecutar el agente. "
        "No lee el catálogo ni ningún otro registro, y no importa yaml."
    ),
    "app/infrastructure/state/json_pipeline_registry.py": (
        "Registro de pipelines (ADR 0014): lee y escribe su estado en JSON para "
        "que las fases del ciclo de vida completo se puedan consultar y para que "
        "la reconciliación tras un reinicio lo deje en 'failed' limpio. No lee el "
        "catálogo ni ningún otro registro, y no importa yaml."
    ),
    "app/infrastructure/state/file_report_store.py": (
        "Almacén de informes del revisor (ADR 0014): escribe el markdown ya "
        "redactado en reports/ y no lee nada del catálogo ni de otro registro."
    ),
    "app/infrastructure/process/claude_code_executor.py": (
        "Ejecutor de Claude Code (ADR 0010): abre ficheros temporales para "
        "acotar stdout y stderr sin cargarlos en memoria. NO lee ningún fichero "
        "del proyecto ni del workspace, y NO lee la sesión OAuth: la credencial "
        "la localiza el propio Claude Code a través de CLAUDE_CONFIG_DIR, así "
        "que este módulo nunca toca un secreto."
    ),
    "app/infrastructure/ai_providers/http_model_catalog.py": (
        "Selector de modelos vivo (ADR 0018): lee exclusivamente la respuesta "
        "HTTP del proveedor (urllib.request.urlopen), no ficheros del proyecto "
        "ni credenciales persistidas."
    ),
}


def _modulos_de_la_aplicacion() -> list[Path]:
    return sorted((REPO_ROOT / "backend" / "app").rglob("*.py"))


def test_solo_los_adaptadores_de_catalogo_importan_yaml() -> None:
    """Solo los dos catálogos leen YAML: cada uno es la fuente de verdad del suyo.

    El de proyectos (config/projects.yaml) y el de agentes (agents/<rol>/agent.yaml).
    Cualquier otro módulo que importe yaml rompe la suite: el acceso debe pasar
    por su puerto (ProjectCatalog / YamlAgentCatalog).
    """
    culpables = [
        modulo.relative_to(REPO_ROOT / "backend").as_posix()
        for modulo in _modulos_de_la_aplicacion()
        if "import yaml" in modulo.read_text(encoding="utf-8")
    ]

    assert culpables == IMPORTADORES_YAML_AUTORIZADOS, (
        f"Estos módulos importan YAML directamente: {culpables}. "
        "Solo los catálogos de proyectos y de agentes pueden leer YAML."
    )


def test_solo_los_adaptadores_autorizados_leen_ficheros_del_disco() -> None:
    """Solo los adaptadores de la lista blanca hacen E/S de ficheros.

    Se comprueba la E/S en sí, no el nombre del fichero: un módulo podría leer
    el catálogo sin importar YAML. Mencionar un fichero en un comentario o en un
    mensaje de error sí vale; lo que no vale es abrirlo.

    Un tercer módulo que empiece a leer ficheros rompe este test **aunque el
    cambio parezca inocuo**. Ese es justo el punto: que la decisión pase por una
    revisión y no se cuele.
    """
    lecturas = ("open(", ".read_text(", ".read_bytes(", ".open(")
    lectores = {
        modulo.relative_to(REPO_ROOT / "backend").as_posix()
        for modulo in _modulos_de_la_aplicacion()
        if any(marca in modulo.read_text(encoding="utf-8") for marca in lecturas)
    }
    autorizados = set(ADAPTADORES_AUTORIZADOS_A_LEER_FICHEROS)

    no_autorizados = sorted(lectores - autorizados)
    assert not no_autorizados, (
        f"Estos módulos leen ficheros sin estar autorizados: {no_autorizados}. "
        "El acceso al catálogo debe pasar por el puerto ProjectCatalog, y el "
        "estado persistido por el puerto WorkspaceRegistry. Si un adaptador "
        "nuevo necesita E/S, añádelo a ADAPTADORES_AUTORIZADOS_A_LEER_FICHEROS "
        "con su motivo, y que se revise en el diff."
    )

    # Una entrada que ya no lee ficheros es permiso concedido de más: se retira.
    sobrantes = sorted(autorizados - lectores)
    assert not sobrantes, (
        f"Estos adaptadores ya no leen ficheros: {sobrantes}. Retíralos de la lista de autorizados."
    )


def test_la_capa_de_aplicacion_no_usa_pathlib_ni_subprocesos() -> None:
    """Los casos de uso hablan con puertos, no con el sistema de ficheros."""
    aplicacion = sorted((REPO_ROOT / "backend" / "app" / "application").rglob("*.py"))
    culpables = [
        modulo.name
        for modulo in aplicacion
        if any(
            marca in modulo.read_text(encoding="utf-8")
            for marca in ("import pathlib", "from pathlib", "import subprocess", "import yaml")
        )
    ]

    assert not culpables, f"La capa de aplicación toca infraestructura: {culpables}"


# --- Configuración válida --------------------------------------------------


def test_configuracion_valida_carga(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)

    factory = catalog.get(ProjectKey.FACTORY)
    assert factory is not None
    assert factory.name == "CMG AI Factory"
    assert factory.commands.has(CommandName.TEST)
    assert factory.toolchain.package_managers == ("uv",)
    assert factory.preferred_agents[0].model == "claude-sonnet-5"


def test_proyecto_inexistente_devuelve_none(tmp_path: Path) -> None:
    assert _catalog(tmp_path).get(ProjectKey.ERP) is None


# --- Errores de estructura -------------------------------------------------


def test_version_desconocida_se_rechaza(tmp_path: Path) -> None:
    data = copy.deepcopy(BASE)
    data["version"] = 99

    with pytest.raises(ConfigurationError, match="version"):
        YamlProjectCatalog(_write(tmp_path, data))


def test_sin_clave_projects_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="projects"):
        YamlProjectCatalog(_write(tmp_path, {"version": 1}))


def test_catalogo_vacio_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        YamlProjectCatalog(_write(tmp_path, {"version": 1, "projects": {}}))


def test_yaml_ilegible_se_rechaza(tmp_path: Path) -> None:
    path = tmp_path / "projects.yaml"
    path.write_text("esto: [no cierra", encoding="utf-8")

    with pytest.raises(ConfigurationError):
        YamlProjectCatalog(path)


def test_fichero_inexistente_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        YamlProjectCatalog(tmp_path / "no-existe.yaml")


def test_clave_de_proyecto_desconocida_se_rechaza(tmp_path: Path) -> None:
    data = copy.deepcopy(BASE)
    data["projects"]["marketing"] = data["projects"]["factory"]

    with pytest.raises(ConfigurationError, match="desconocida"):
        YamlProjectCatalog(_write(tmp_path, data))


def test_campo_obligatorio_ausente_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Falta el campo"):
        _catalog(tmp_path, lambda p, _: p.pop("default_branch"))


# --- Invariantes del dominio ----------------------------------------------


def test_ruta_relativa_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="absoluta"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("local_path", "platform"))


@pytest.mark.parametrize("ruta", ["/etc", "/home/aifactory", "/opt/otra-cosa", "/tmp/x"])
def test_ruta_fuera_del_arbol_permitido_se_rechaza(tmp_path: Path, ruta: str) -> None:
    with pytest.raises(ConfigurationError, match="fuera de"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("local_path", ruta))


def test_ruta_que_escapa_con_puntos_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="fuera de"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("local_path", "/opt/cmg-ai-factory/../etc"),
        )


def test_workspace_fuera_del_arbol_permitido_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="fuera de"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("workspace_path", "/tmp/ws"))


def test_rama_vacia_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="rama principal"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("default_branch", "  "))


def test_nombre_vacio_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="nombre"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("name", ""))


def test_production_access_true_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="producción"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("production_access", True))


@pytest.mark.parametrize(
    "repositorio",
    [
        "https://github.com/camaro734/cmg-ai-factory.git",
        "git@github-platform:camaro734/cmg-ai-factory",
        "camaro734/cmg-ai-factory.git",
        "git@:owner/repo.git",
        "",
    ],
)
def test_repositorio_con_formato_invalido_se_rechaza(tmp_path: Path, repositorio: str) -> None:
    with pytest.raises(ConfigurationError, match="formato SSH"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("repository", repositorio))


@pytest.mark.parametrize(
    "repositorio",
    [
        "git@github.com:camaro734/repo.git",
        "git@github-erp:camaro734/finance-agent.git",
        "git@github-telemetry:camaro734/cmg-telematics.git",
    ],
)
def test_alias_ssh_validos_se_aceptan(tmp_path: Path, repositorio: str) -> None:
    """Los remotos reales usan alias de ~/.ssh/config, no 'github.com'."""
    catalog = _catalog(tmp_path, lambda p, _: p.__setitem__("repository", repositorio))

    assert catalog.get(ProjectKey.FACTORY) is not None


# --- Comandos --------------------------------------------------------------


def test_comando_vacio_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("allowed_commands", {"test": {"argv": []}}),
        )


def test_comando_como_cadena_de_shell_se_rechaza(tmp_path: Path) -> None:
    """Error habitual y peligroso: 'pytest -q' en vez de ['pytest', '-q']."""
    with pytest.raises(ConfigurationError, match="lista de argumentos"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("allowed_commands", {"test": {"argv": "pytest -q"}}),
        )


def test_comando_con_operador_de_shell_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="metacaracteres"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__(
                "allowed_commands", {"test": {"argv": ["pytest", "&&", "rm"]}}
            ),
        )


def test_comando_con_sudo_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="binario prohibido"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("allowed_commands", {"test": {"argv": ["sudo", "pytest"]}}),
        )


def test_comando_desconocido_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Comando desconocido"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("allowed_commands", {"deploy": {"argv": ["make"]}}),
        )


# --- Capacidades -----------------------------------------------------------


def test_run_tests_sin_comando_de_test_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="run_tests"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("allowed_commands", {}))


def test_run_tests_sin_framework_en_toolchain_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="framework de pruebas"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__("toolchain", {"package_managers": ["uv"]}),
        )


def test_open_pull_request_requiere_repositorio(tmp_path: Path) -> None:
    """No se puede declarar sin repositorio; y sin repositorio no valida el formato."""
    with pytest.raises(ConfigurationError):
        _catalog(
            tmp_path,
            lambda p, _: (
                p.__setitem__("repository", ""),
                p.__setitem__("capabilities", ["read", "open_pull_request"]),
            ),
        )


def test_capacidad_desconocida_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Capacidad desconocida"):
        _catalog(tmp_path, lambda p, _: p.__setitem__("capabilities", ["deploy_to_prod"]))


# --- Toolchain y agentes preferidos ---------------------------------------


def test_campo_desconocido_en_toolchain_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="desconocidos"):
        _catalog(
            tmp_path,
            lambda p, _: p["toolchain"].__setitem__("inventado", "x"),
        )


def test_rol_de_agente_desconocido_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Rol de agente desconocido"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__(
                "preferred_agents",
                [{"role": "arquitecto", "provider": "anthropic", "model": "x"}],
            ),
        )


def test_rol_repetido_en_preferred_agents_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="repite un rol"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__(
                "preferred_agents",
                [
                    {"role": "developer", "provider": "anthropic", "model": "a"},
                    {"role": "developer", "provider": "anthropic", "model": "b"},
                ],
            ),
        )


def test_agente_preferido_sin_modelo_se_rechaza(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Falta el campo"):
        _catalog(
            tmp_path,
            lambda p, _: p.__setitem__(
                "preferred_agents", [{"role": "developer", "provider": "anthropic"}]
            ),
        )
