"""Dónde puede ejecutarse un comando. Reglas puras.

Este módulo responde a una sola pregunta —**¿en qué directorio, si es que en
alguno?**— y la responde sin lanzar procesos, sin consultar git y sin leer
ficheros: recibe las rutas y la entrada de `git worktree list` ya obtenidas, y
decide.

Vive en el dominio, y no en el caso de uso, por dos motivos. Primero, porque así
se puede probar exhaustivamente cada forma de escape sin crear un repositorio.
Segundo, porque la capa de aplicación no debe tocar rutas: hay un test
estructural que lo comprueba.

**El repositorio principal está descartado por cinco vías distintas**, no por
una. Cualquiera de las cinco bastaría en el camino normal; existen las cinco
porque la que falle no debe ser la única.
"""

from __future__ import annotations

from pathlib import Path

from app.domain.entities.project_command import ProjectCommand
from app.domain.entities.workspace import WorktreeEntry
from app.domain.exceptions import AIFactoryError
from app.domain.ports.command_executor import CommandInvocation
from app.domain.services.workspace_rules import is_ai_branch, is_within, resolve


class CommandTargetError(AIFactoryError):
    """El destino no admite ejecutar nada.

    Quien lo traduce a HTTP responde 409: no es un error de forma de la petición
    sino un "el estado actual no permite esto". Los mensajes están escritos a
    mano y no contienen rutas.
    """


def find_worktree(worktrees: tuple[WorktreeEntry, ...], path: Path) -> WorktreeEntry | None:
    """Busca la entrada de `git worktree list` correspondiente a una ruta.

    Las rutas se resuelven —siguiendo enlaces simbólicos— **antes** de comparar,
    para que un enlace no haga pasar un directorio por otro.
    """
    objetivo = resolve(path)
    return next((entrada for entrada in worktrees if resolve(entrada.path) == objetivo), None)


def resolve_workdir(
    *,
    workspace_path: Path,
    project_local_path: Path,
    project_workspace_path: Path,
    worktree: WorktreeEntry,
    execution_branch: str,
    default_branch: str,
    workdir: str,
) -> Path:
    """Directorio donde ejecutar el comando, o `CommandTargetError`.

    Se asume que `worktree` corresponde ya a `workspace_path` (lo ha resuelto
    `find_worktree`): aquí se comprueba qué es ese worktree, no cuál es.
    """
    raiz = resolve(workspace_path)
    principal = resolve(project_local_path)

    # (1) Dentro del área de workspaces del proyecto, ya resuelta: un enlace
    #     simbólico que apuntara fuera no debe colarse como si estuviera dentro.
    if not is_within(raiz, project_workspace_path):
        raise CommandTargetError("El workspace queda fuera del área permitida; no se ejecuta nada.")

    # (2) Ni es el repositorio principal, ni cuelga de él, ni lo contiene.
    if raiz == principal or raiz.is_relative_to(principal) or principal.is_relative_to(raiz):
        raise CommandTargetError(
            "El workspace se solapa con el repositorio principal del proyecto; no se ejecuta nada."
        )

    # (3) Git debe reconocerlo como worktree suyo, y no como el principal.
    if worktree.is_main:
        raise CommandTargetError("No se ejecuta nada en el worktree principal del repositorio.")

    # (4) Rama ai/*, nunca la principal.
    if not is_ai_branch(worktree.branch):
        raise CommandTargetError("El workspace no está en una rama 'ai/'; no se ejecuta nada.")
    if worktree.branch == default_branch:
        raise CommandTargetError("No se ejecuta nada en la rama principal del proyecto.")

    # (5) Y debe ser la rama de esta ejecución, no otra cualquiera.
    if worktree.branch != execution_branch:
        raise CommandTargetError(
            "El workspace no está en la rama de la ejecución; no se ejecuta nada."
        )

    # El workdir del catálogo es relativo y sin '..' por invariante de
    # ProjectCommand, pero se verifica contenido igual: cinturón y tirantes.
    directorio = resolve(raiz / workdir)
    if directorio != raiz and not directorio.is_relative_to(raiz):
        raise CommandTargetError("El directorio de trabajo del comando queda fuera del workspace.")

    return directorio


def known_paths(
    *,
    workspace_path: Path,
    project_local_path: Path,
    project_workspace_path: Path,
) -> tuple[tuple[str, str], ...]:
    """Rutas que se sustituyen por marcadores antes de guardar o devolver nada.

    Se devuelven tanto la forma resuelta como la original: si el área de
    workspaces pasa por un enlace simbólico, la salida de un comando puede traer
    cualquiera de las dos, y sustituir solo una dejaría la otra visible.
    """
    candidatas = (
        (resolve(workspace_path), "<workspace>"),
        (workspace_path, "<workspace>"),
        (resolve(project_local_path), "<repo>"),
        (project_local_path, "<repo>"),
        (resolve(project_workspace_path), "<workspaces>"),
        (project_workspace_path, "<workspaces>"),
    )
    return tuple((str(ruta), marcador) for ruta, marcador in candidatas)


def build_invocation(
    *,
    command: ProjectCommand,
    timeout_seconds: int,
    workspace_path: Path,
    project_local_path: Path,
    project_workspace_path: Path,
    worktree: WorktreeEntry,
    execution_branch: str,
    default_branch: str,
    network: bool = False,
) -> CommandInvocation:
    """Invocación completa: `argv` del catálogo y `cwd` ya comprobado.

    Es el único camino por el que un comando llega al ejecutor, y por tanto el
    único sitio donde hay que mirar para saber qué puede ejecutarse y dónde. La
    capa de aplicación no construye rutas: pide esto.

    `network`, igual que `timeout_seconds`, lo decide quien llama —normalmente
    `command_run_rules.requires_network(command.name)`—: este módulo no importa
    `command_run_rules` porque no le corresponde decidir políticas, solo dónde.
    """
    return CommandInvocation(
        # Tal cual está declarado en el catálogo. Ni se añade, ni se quita, ni se
        # interpola nada: lo que se ejecuta es exactamente lo que está escrito.
        argv=command.argv,
        cwd=resolve_workdir(
            workspace_path=workspace_path,
            project_local_path=project_local_path,
            project_workspace_path=project_workspace_path,
            worktree=worktree,
            execution_branch=execution_branch,
            default_branch=default_branch,
            workdir=command.workdir,
        ),
        timeout_seconds=timeout_seconds,
        network=network,
    )
