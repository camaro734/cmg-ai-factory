"""Command Runner de extremo a extremo (ADR 0009).

Aquí se ejecutan procesos de verdad: repositorio Git temporal, worktree real,
registros en disco y `SandboxedCommandExecutor`. Nada ocurre bajo
`/opt/cmg-ai-factory`: todo vive en `tmp_path`.

Los comandos del catálogo de prueba son `python3` y `sleep`, que existen en
cualquier máquina y no necesitan red. El nombre del comando sí es uno de los del
conjunto cerrado (`test`, `lint`, `typecheck`, `build`): eso es lo que se está
ejercitando.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.application.use_cases.command_run_commands import RunCommand
from app.application.use_cases.workspace_commands import CreateWorkspace
from app.core.exceptions import ConflictError, NotFoundError
from app.domain.entities import project_metadata as project_metadata_module
from app.domain.entities.agent import AgentRole
from app.domain.entities.ai_branch import AiBranch
from app.domain.entities.command_run import CommandRunStatus
from app.domain.entities.execution import (
    ExecutionId,
    ExecutionRecord,
    ExecutionStatus,
    ExecutionStep,
)
from app.domain.entities.execution_plan import PlanStepKind, RiskLevel
from app.domain.entities.project_capabilities import Capability, ProjectCapabilities
from app.domain.entities.project_command import (
    CommandName,
    ProjectCommand,
    ProjectCommandSet,
)
from app.domain.entities.project_key import ProjectKey
from app.domain.entities.project_metadata import ProjectMetadata, ProjectToolchain
from app.domain.entities.workspace import Workspace
from app.domain.exceptions import DomainValidationError
from app.domain.services import command_run_rules, workspace_rules
from app.infrastructure.git.local_workspace_git import LocalWorkspaceGit
from app.infrastructure.process.sandboxed_command_executor import SandboxedCommandExecutor
from app.infrastructure.state.file_command_lock import FileCommandLock
from app.infrastructure.state.json_command_run_registry import JsonCommandRunRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from tests.conftest import REPOSITORIO_DE_PRUEBA, CatalogoDeUnProyecto

RAMA = "ai/task/comandos"
EJECUCION = "exec--comandos--0123456789ab"

# PATH mínimo para los comandos de prueba. Ni se hereda, ni se amplía.
PATH_DE_PRUEBA = "/usr/local/bin:/usr/bin:/bin"

# Módulo que con toda seguridad no existe: `python3 -m` sale con código 1.
MODULO_INEXISTENTE = "modulo_que_no_existe_xyz"


# --- Catálogo de prueba -----------------------------------------------------


def _comandos() -> ProjectCommandSet:
    """Comandos reales, con nombres del conjunto cerrado.

    Ninguno tiene metacaracteres, rutas absolutas ni interpolación: pasan la
    política de `command_policy`, que el runner vuelve a aplicar antes de lanzar.
    """
    return ProjectCommandSet(
        commands=(
            ProjectCommand(name=CommandName.TEST, argv=("python3", "delator.py"), workdir="."),
            ProjectCommand(name=CommandName.LINT, argv=("python3", "-V"), workdir="."),
            ProjectCommand(
                name=CommandName.TYPECHECK,
                argv=("python3", "-m", MODULO_INEXISTENTE),
                workdir=".",
            ),
            ProjectCommand(name=CommandName.BUILD, argv=("sleep", "60"), workdir="."),
            ProjectCommand(
                name=CommandName.COMPOSE_CONFIG,
                argv=("docker", "compose", "config", "-q"),
                workdir=".",
            ),
        )
    )


@pytest.fixture
def proyecto_ejecutable(
    repositorio_temporal: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> ProjectMetadata:
    monkeypatch.setattr(project_metadata_module, "ALLOWED_ROOT", tmp_path)
    return ProjectMetadata(
        key=ProjectKey.ERP,
        name="Proyecto ejecutable de prueba",
        local_path=repositorio_temporal,
        workspace_path=tmp_path / "workspaces" / "erp",
        repository=REPOSITORIO_DE_PRUEBA,
        default_branch="main",
        commands=_comandos(),
        capabilities=ProjectCapabilities(
            frozenset({Capability.READ, Capability.CREATE_WORKSPACE, Capability.RUN_TESTS})
        ),
        toolchain=ProjectToolchain(test_framework="pytest"),
    )


@pytest.fixture
def catalogo(proyecto_ejecutable: ProjectMetadata) -> CatalogoDeUnProyecto:
    return CatalogoDeUnProyecto(proyecto_ejecutable)


@pytest.fixture
def registro_de_comandos(tmp_path: Path) -> JsonCommandRunRegistry:
    return JsonCommandRunRegistry(tmp_path / "state" / "command_runs")


@pytest.fixture
def bloqueo(tmp_path: Path) -> FileCommandLock:
    return FileCommandLock(tmp_path / "state" / "locks")


@pytest.fixture
def ejecutor(tmp_path: Path) -> SandboxedCommandExecutor:
    return SandboxedCommandExecutor(path=PATH_DE_PRUEBA, home=tmp_path / "state" / "command-home")


@pytest.fixture
def workspace_preparado(
    catalogo: CatalogoDeUnProyecto,
    workspace_git: LocalWorkspaceGit,
    workspace_registry: JsonWorkspaceRegistry,
) -> Workspace:
    """Workspace real: worktree de git en una rama ai/*, con su registro."""
    return CreateWorkspace(catalogo, workspace_git, workspace_registry).execute(
        project_key=ProjectKey.ERP.value, branch=RAMA, created_by="test-admin"
    )


@pytest.fixture
def ejecuciones(tmp_path: Path, workspace_preparado: Workspace) -> JsonExecutionRegistry:
    """Registro con una ejecución ya en `prepared`, apuntando al workspace."""
    registro = JsonExecutionRegistry(tmp_path / "state" / "executions")
    registro.save_new(_ejecucion_preparada(workspace_preparado))
    return registro


def _ejecucion_preparada(
    workspace: Workspace, status: ExecutionStatus = ExecutionStatus.PREPARED
) -> ExecutionRecord:
    ahora = datetime.now(UTC)
    return ExecutionRecord(
        execution_id=ExecutionId(EJECUCION),
        work_request_id="peticion-comandos",
        project_key=ProjectKey.ERP,
        agent=AgentRole.DEVELOPER,
        risk=RiskLevel.LOW,
        requires_human_approval=False,
        steps=(ExecutionStep(order=1, kind=PlanStepKind.RUN_VERIFICATIONS),),
        step_count=1,
        plan_fingerprint="f" * 64,
        description_digest="abc123",
        branch=AiBranch(RAMA),
        status=status,
        created_at=ahora,
        created_by="test-admin",
        updated_at=ahora,
        workspace_id=workspace.record.workspace_id,
    )


@pytest.fixture
def ejecutar_comando(
    catalogo: CatalogoDeUnProyecto,
    ejecuciones: JsonExecutionRegistry,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> RunCommand:
    return RunCommand(
        catalogo,
        ejecuciones,
        workspace_registry,
        workspace_git,
        registro_de_comandos,
        ejecutor,
        bloqueo,
    )


# --- Camino feliz -----------------------------------------------------------


def test_un_comando_declarado_se_ejecuta_y_se_registra(
    ejecutar_comando: RunCommand, registro_de_comandos: JsonCommandRunRegistry
) -> None:
    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="lint",
        run_request_id="run-1",
        requested_by="test-admin",
    )

    assert record.status is CommandRunStatus.SUCCEEDED
    assert record.exit_code == 0
    assert record.command_name is CommandName.LINT
    assert record.execution_id == EJECUCION
    assert record.requested_by == "test-admin"
    assert record.duration_ms is not None and record.duration_ms >= 0
    assert record.finished_at is not None and record.finished_at >= record.started_at
    assert "Python 3" in record.output.stdout

    # Y queda en disco, legible, con el mismo contenido.
    guardado = registro_de_comandos.get(record.run_id)
    assert guardado is not None
    assert guardado.status is CommandRunStatus.SUCCEEDED


def test_un_comando_que_falla_se_registra_como_failed(ejecutar_comando: RunCommand) -> None:
    """Un código de salida distinto de cero es un resultado, no un error 500."""
    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="typecheck",
        run_request_id="run-falla",
        requested_by="test-admin",
    )

    assert record.status is CommandRunStatus.FAILED
    assert record.exit_code != 0
    assert MODULO_INEXISTENTE in record.output.stderr


def test_el_plazo_vencido_mata_el_proceso_y_marca_timed_out(
    ejecutar_comando: RunCommand, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(command_run_rules.TIMEOUTS, CommandName.BUILD, 1)

    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="build",
        run_request_id="run-lento",
        requested_by="test-admin",
    )

    assert record.status is CommandRunStatus.TIMED_OUT
    # Un proceso interrumpido no aporta código propio.
    assert record.exit_code is None
    assert record.timeout_seconds == 1


def test_el_identificador_sale_del_run_request_id(ejecutar_comando: RunCommand) -> None:
    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="lint",
        run_request_id="run-identificado",
        requested_by="test-admin",
    )

    esperado = command_run_rules.build_command_run_id("run-identificado", CommandName.LINT)
    assert record.run_id == esperado


# --- Lo que no se ejecuta ---------------------------------------------------


def test_compose_config_se_rechaza_aunque_este_en_el_catalogo(
    ejecutar_comando: RunCommand, registro_de_comandos: JsonCommandRunRegistry
) -> None:
    """D1: sigue declarado como información, pero no se ejecuta."""
    with pytest.raises(ConflictError, match="socket de Docker"):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="compose_config",
            run_request_id="run-docker",
            requested_by="test-admin",
        )

    # Ni se registra el intento como ejecución: no ha corrido nada.
    assert registro_de_comandos.list_all() == ()


def test_un_comando_libre_no_llega_al_catalogo(ejecutar_comando: RunCommand) -> None:
    """Lo que no es un CommandName no existe para el runner."""
    with pytest.raises(NotFoundError):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="rm -rf /",
            run_request_id="run-libre",
            requested_by="test-admin",
        )


def test_un_comando_no_declarado_por_el_proyecto_no_se_ejecuta(
    proyecto_ejecutable: ProjectMetadata,
    ejecuciones: JsonExecutionRegistry,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> None:
    """El catálogo manda: un comando que el proyecto no declara no existe."""
    sin_lint = ProjectCommandSet(
        commands=tuple(c for c in _comandos().commands if c.name is not CommandName.LINT)
    )
    proyecto = ProjectMetadata(
        key=proyecto_ejecutable.key,
        name=proyecto_ejecutable.name,
        local_path=proyecto_ejecutable.local_path,
        workspace_path=proyecto_ejecutable.workspace_path,
        repository=proyecto_ejecutable.repository,
        default_branch=proyecto_ejecutable.default_branch,
        commands=sin_lint,
        capabilities=proyecto_ejecutable.capabilities,
        toolchain=proyecto_ejecutable.toolchain,
    )

    with pytest.raises(NotFoundError):
        RunCommand(
            CatalogoDeUnProyecto(proyecto),
            ejecuciones,
            workspace_registry,
            workspace_git,
            registro_de_comandos,
            ejecutor,
            bloqueo,
        ).execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-sin-lint",
            requested_by="test-admin",
        )


def test_test_exige_la_capacidad_run_tests(
    proyecto_ejecutable: ProjectMetadata,
    ejecuciones: JsonExecutionRegistry,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> None:
    """D5: `test` sin `run_tests` declarado no se ejecuta."""
    sin_capacidad = ProjectMetadata(
        key=proyecto_ejecutable.key,
        name=proyecto_ejecutable.name,
        local_path=proyecto_ejecutable.local_path,
        workspace_path=proyecto_ejecutable.workspace_path,
        repository=proyecto_ejecutable.repository,
        default_branch=proyecto_ejecutable.default_branch,
        commands=proyecto_ejecutable.commands,
        capabilities=ProjectCapabilities(frozenset({Capability.READ})),
        toolchain=proyecto_ejecutable.toolchain,
    )

    with pytest.raises(DomainValidationError, match="run_tests"):
        RunCommand(
            CatalogoDeUnProyecto(sin_capacidad),
            ejecuciones,
            workspace_registry,
            workspace_git,
            registro_de_comandos,
            ejecutor,
            bloqueo,
        ).execute(
            execution_id=EJECUCION,
            command_name="test",
            run_request_id="run-sin-capacidad",
            requested_by="test-admin",
        )


@pytest.mark.parametrize(
    "estado",
    [
        ExecutionStatus.PENDING_APPROVAL,
        ExecutionStatus.READY,
        ExecutionStatus.PREPARING_WORKSPACE,
        ExecutionStatus.CANCELLED,
        ExecutionStatus.FAILED,
    ],
)
def test_solo_se_ejecuta_desde_prepared(
    estado: ExecutionStatus,
    tmp_path: Path,
    catalogo: CatalogoDeUnProyecto,
    workspace_preparado: Workspace,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> None:
    registro = JsonExecutionRegistry(tmp_path / "state" / "otras")
    registro.save_new(_ejecucion_preparada(workspace_preparado, status=estado))

    with pytest.raises(ConflictError, match="prepared"):
        RunCommand(
            catalogo,
            registro,
            workspace_registry,
            workspace_git,
            registro_de_comandos,
            ejecutor,
            bloqueo,
        ).execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-estado",
            requested_by="test-admin",
        )


def test_una_ejecucion_inexistente_no_ejecuta_nada(ejecutar_comando: RunCommand) -> None:
    with pytest.raises(NotFoundError):
        ejecutar_comando.execute(
            execution_id="exec--no-existe--0123456789ab",
            command_name="lint",
            run_request_id="run-fantasma",
            requested_by="test-admin",
        )


def test_un_workspace_sin_registro_de_la_fabrica_no_se_usa(
    catalogo: CatalogoDeUnProyecto,
    ejecuciones: JsonExecutionRegistry,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
    tmp_path: Path,
) -> None:
    """Sin registro, el workspace no es gestionado, y no se ejecuta nada en él."""
    registro_vacio = JsonWorkspaceRegistry(tmp_path / "state" / "vacio")

    with pytest.raises(ConflictError, match="no gestionado"):
        RunCommand(
            catalogo,
            ejecuciones,
            registro_vacio,
            workspace_git,
            registro_de_comandos,
            ejecutor,
            bloqueo,
        ).execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-sin-registro",
            requested_by="test-admin",
        )


# --- Duplicados y concurrencia ---------------------------------------------


def test_un_run_request_id_ya_usado_devuelve_conflicto(ejecutar_comando: RunCommand) -> None:
    """Un resultado anterior nunca se sobrescribe."""
    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="lint",
        run_request_id="run-repetido",
        requested_by="test-admin",
    )

    with pytest.raises(ConflictError, match="run_request_id"):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-repetido",
            requested_by="test-admin",
        )


def test_relanzar_con_otro_run_request_id_si_funciona(
    ejecutar_comando: RunCommand, registro_de_comandos: JsonCommandRunRegistry
) -> None:
    """Relanzar es una decisión explícita, y queda registrada aparte."""
    for peticion in ("run-a", "run-b"):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id=peticion,
            requested_by="test-admin",
        )

    assert len(registro_de_comandos.list_all()) == 2


def test_no_se_lanza_un_segundo_comando_con_el_bloqueo_tomado(
    ejecutar_comando: RunCommand, bloqueo: FileCommandLock
) -> None:
    """D6: 409, sin lanzar proceso y sin tocar el bloqueo existente."""
    with bloqueo.hold(EJECUCION), pytest.raises(ConflictError, match="comando en curso"):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-concurrente",
            requested_by="test-admin",
        )


def test_el_bloqueo_se_libera_aunque_el_comando_falle(
    ejecutar_comando: RunCommand, bloqueo: FileCommandLock, tmp_path: Path
) -> None:
    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="typecheck",
        run_request_id="run-fallido",
        requested_by="test-admin",
    )

    # Si no se hubiera liberado, esto lanzaría.
    with bloqueo.hold(EJECUCION):
        pass

    assert list((tmp_path / "state" / "locks").glob("*.lock")) == []


def test_el_bloqueo_se_libera_aunque_venza_el_plazo(
    ejecutar_comando: RunCommand, bloqueo: FileCommandLock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(command_run_rules.TIMEOUTS, CommandName.BUILD, 1)

    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="build",
        run_request_id="run-vencido",
        requested_by="test-admin",
    )

    with bloqueo.hold(EJECUCION):
        pass


def test_un_bloqueo_huerfano_no_se_borra_solo(bloqueo: FileCommandLock, tmp_path: Path) -> None:
    """En v1 decide una persona: borrar un bloqueo vivo sería el fallo que evita."""
    directorio = tmp_path / "state" / "locks"
    directorio.mkdir(parents=True)
    huerfano = directorio / f"{EJECUCION}.lock"
    huerfano.write_text("pid=99999\n", encoding="utf-8")

    with pytest.raises(Exception, match=EJECUCION), bloqueo.hold(EJECUCION):
        pass  # pragma: no cover

    assert huerfano.exists()


# --- Seguridad de la salida y del entorno -----------------------------------


def test_la_salida_no_contiene_rutas_absolutas(
    ejecutar_comando: RunCommand, workspace_preparado: Workspace
) -> None:
    """El comando imprime su cwd; lo que se guarda no lleva la ruta."""
    _escribir_delator(workspace_preparado.record.path)

    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-delator",
        requested_by="test-admin",
    )

    assert "<workspace>" in record.output.stdout
    assert "/opt/" not in record.output.stdout
    assert str(workspace_preparado.record.path) not in record.output.stdout


def test_el_proceso_no_hereda_las_variables_del_servidor(
    ejecutar_comando: RunCommand,
    workspace_preparado: Workspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El entorno se construye desde cero: nada del proceso servidor pasa."""
    monkeypatch.setenv("AFA_API_KEYS", "clave-secreta-del-servidor")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-no-debe-heredarse-jamas")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agente-ssh")

    _escribir_delator(workspace_preparado.record.path)

    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-entorno",
        requested_by="test-admin",
    )

    assert "AFA_API_KEYS" not in record.output.stdout
    assert "ANTHROPIC_API_KEY" not in record.output.stdout
    assert "SSH_AUTH_SOCK" not in record.output.stdout
    assert "clave-secreta-del-servidor" not in record.output.stdout


def test_el_entorno_del_ejecutor_es_exactamente_el_declarado(
    ejecutor: SandboxedCommandExecutor,
) -> None:
    """Añadir una variable aquí es una decisión de seguridad, y se ve en el diff."""
    entorno = ejecutor._build_env()  # noqa: SLF001 - se comprueba justo esto

    assert set(entorno) == {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TZ",
        "CI",
        "NO_COLOR",
        "TERM",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "GIT_TERMINAL_PROMPT",
        "GIT_ASKPASS",
        "GIT_SSH_COMMAND",
        "GIT_OPTIONAL_LOCKS",
        "UV_OFFLINE",
        "UV_NO_SYNC",
        "npm_config_offline",
        "npm_config_audit",
        "npm_config_fund",
        "npm_config_update_notifier",
    }
    assert entorno["PATH"] == PATH_DE_PRUEBA
    assert entorno["GIT_SSH_COMMAND"] == "false"


def test_allow_network_solo_quita_las_tres_variables_de_offline(
    ejecutor: SandboxedCommandExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """La excepción de red es estrecha: nada de AFA, claves ni SSH_AUTH_SOCK aparece nunca."""
    monkeypatch.setenv("AFA_API_KEYS", "clave-secreta-del-servidor")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agente-ssh")

    entorno = ejecutor._build_env(allow_network=True)  # noqa: SLF001 - se comprueba justo esto

    assert set(entorno) == {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TZ",
        "CI",
        "NO_COLOR",
        "TERM",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONUNBUFFERED",
        "GIT_TERMINAL_PROMPT",
        "GIT_ASKPASS",
        "GIT_SSH_COMMAND",
        "GIT_OPTIONAL_LOCKS",
        "npm_config_audit",
        "npm_config_fund",
        "npm_config_update_notifier",
    }
    assert "AFA_API_KEYS" not in entorno
    assert "SSH_AUTH_SOCK" not in entorno
    assert entorno["GIT_SSH_COMMAND"] == "false"


def test_la_salida_enorme_no_se_guarda_entera(
    ejecutar_comando: RunCommand, workspace_preparado: Workspace
) -> None:
    """Un comando verboso no convierte el registro en un almacén de logs."""
    _escribir_charlatan(workspace_preparado.record.path)

    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-charlatan",
        requested_by="test-admin",
    )

    assert record.output.stdout_truncated is True
    assert len(record.output.stdout.encode("utf-8")) <= 8 * 1024


# --- El repositorio principal no se toca ------------------------------------


def test_ejecutar_no_modifica_el_repositorio_principal(
    ejecutar_comando: RunCommand, repositorio_temporal: Path
) -> None:
    """Ni contenido, ni rama, ni limpieza: igual antes y después."""
    antes = _estado_del_repositorio(repositorio_temporal)

    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="lint",
        run_request_id="run-intacto",
        requested_by="test-admin",
    )

    assert _estado_del_repositorio(repositorio_temporal) == antes


def test_el_comando_corre_dentro_del_workspace_y_no_en_el_repositorio(
    ejecutar_comando: RunCommand, workspace_preparado: Workspace, repositorio_temporal: Path
) -> None:
    """El delator escribe un fichero: aparece en el workspace, no en el repo."""
    _escribir_delator(workspace_preparado.record.path)

    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-donde",
        requested_by="test-admin",
    )

    assert (workspace_preparado.record.path / "estuve-aqui.txt").exists()
    assert not (repositorio_temporal / "estuve-aqui.txt").exists()


def test_un_workspace_que_apunta_al_repositorio_principal_se_rechaza(
    catalogo: CatalogoDeUnProyecto,
    proyecto_ejecutable: ProjectMetadata,
    ejecuciones: JsonExecutionRegistry,
    workspace_registry: JsonWorkspaceRegistry,
    workspace_preparado: Workspace,
    workspace_git: LocalWorkspaceGit,
    registro_de_comandos: JsonCommandRunRegistry,
    ejecutor: SandboxedCommandExecutor,
    bloqueo: FileCommandLock,
) -> None:
    """Registro manipulado para apuntar al repo principal: se rechaza igual."""
    from dataclasses import replace as _replace

    workspace_registry.save(
        _replace(workspace_preparado.record, path=proyecto_ejecutable.local_path)
    )

    with pytest.raises(ConflictError, match="área permitida|repositorio principal"):
        RunCommand(
            catalogo,
            ejecuciones,
            workspace_registry,
            workspace_git,
            registro_de_comandos,
            ejecutor,
            bloqueo,
        ).execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-repo-principal",
            requested_by="test-admin",
        )


def test_el_workspace_debe_estar_en_la_rama_de_la_ejecucion(
    ejecutar_comando: RunCommand, workspace_preparado: Workspace
) -> None:
    """Si alguien cambia la rama del worktree, deja de poder ejecutarse."""
    subprocess.run(
        ["git", "switch", "-c", "ai/task/otra"],
        cwd=workspace_preparado.record.path,
        check=True,
        capture_output=True,
    )

    with pytest.raises(ConflictError, match="rama de la ejecución"):
        ejecutar_comando.execute(
            execution_id=EJECUCION,
            command_name="lint",
            run_request_id="run-otra-rama",
            requested_by="test-admin",
        )


# --- Utilidades -------------------------------------------------------------


def _escribir_delator(workspace: Path) -> None:
    """Script que delata cwd, entorno y deja rastro de dónde corrió."""
    (workspace / "delator.py").write_text(
        "import os\n"
        "print('cwd', os.getcwd())\n"
        "print('env', sorted(os.environ))\n"
        "open('estuve-aqui.txt', 'w').write('si')\n",
        encoding="utf-8",
    )


def _escribir_charlatan(workspace: Path) -> None:
    (workspace / "delator.py").write_text(
        "for i in range(200000):\n    print('linea de relleno numero', i)\n",
        encoding="utf-8",
    )


def _estado_del_repositorio(repo: Path) -> tuple[object, ...]:
    ficheros = {
        (p.relative_to(repo).as_posix(), p.read_bytes())
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    rama = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    estado = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return (frozenset(ficheros), rama, estado)


def test_los_ficheros_temporales_no_quedan_en_disco(
    ejecutar_comando: RunCommand,
    workspace_preparado: Workspace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """stdout y stderr van a temporales, y los temporales se borran siempre.

    Se redirige el directorio temporal a `tmp_path` para observar solo los
    nuestros: contar los de `/tmp` dependería de qué más corre en la máquina.
    """
    temporales = tmp_path / "tmp"
    temporales.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporales))

    _escribir_charlatan(workspace_preparado.record.path)

    ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-temporales",
        requested_by="test-admin",
    )

    assert list(temporales.iterdir()) == []


def test_el_ejecutor_no_hereda_el_directorio_de_trabajo_del_servidor(
    ejecutar_comando: RunCommand, workspace_preparado: Workspace
) -> None:
    """El cwd es el del workspace, no el del proceso que sirve la API."""
    _escribir_delator(workspace_preparado.record.path)

    record = ejecutar_comando.execute(
        execution_id=EJECUCION,
        command_name="test",
        run_request_id="run-cwd",
        requested_by="test-admin",
    )

    assert os.getcwd() not in record.output.stdout
    assert "cwd <workspace>" in record.output.stdout


def test_la_ruta_del_workspace_esta_dentro_del_area_del_proyecto(
    workspace_preparado: Workspace, proyecto_ejecutable: ProjectMetadata
) -> None:
    """Comprobación de la premisa: si esto no se cumpliera, el resto no valdría."""
    assert workspace_rules.is_within(
        workspace_preparado.record.path, proyecto_ejecutable.workspace_path
    )
