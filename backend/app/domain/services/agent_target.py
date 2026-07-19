"""Qué se le pasa a Claude Code, y dónde se ejecuta. Reglas puras.

Este módulo construye la invocación completa —`argv`, `cwd` y plazo— y es el
**único** camino por el que un agente llega al ejecutor. Por tanto es el único
sitio donde hay que mirar para saber qué puede ejecutarse y con qué permisos.

No lanza procesos, no consulta git y no lee ficheros: recibe las rutas y la
entrada de `git worktree list` ya obtenidas, y decide.

**Las cinco comprobaciones de contención no se reimplementan aquí**: se delega en
`command_target.resolve_workdir`, el mismo del ADR 0009. Duplicarlas habría
creado dos listas que pueden divergir, y la que se quedara atrás sería la que
falla.
"""

from __future__ import annotations

from pathlib import Path

from app.domain.entities.workspace import WorktreeEntry
from app.domain.ports.agent_executor import AgentInvocation
from app.domain.services.command_target import resolve_workdir

#: Herramientas que Claude puede usar. Conjunto cerrado y mínimo: leer, buscar y
#: escribir ficheros. `--tools` fija el conjunto **desde la lista blanca**, así
#: que lo que no esté aquí no existe para esa sesión.
#:
#: **Sin `Bash`.** Con `Bash`, la contención del workspace dejaría de ser la
#: frontera real: un `cd` y un `git push` estarían a una llamada de distancia. Es
#: la prohibición que más capacidad quita al agente y la que más protege.
ALLOWED_TOOLS: tuple[str, ...] = ("Read", "Edit", "Write", "Glob", "Grep")

#: La misma prohibición desde el otro lado. La redundancia es deliberada, igual
#: que las cinco comprobaciones de ruta: la que falle no debe ser la única.
DISALLOWED_TOOLS: tuple[str, ...] = (
    "Bash",
    "WebFetch",
    "WebSearch",
    "NotebookEdit",
    "Task",
)

#: Modo de permisos. `acceptEdits` deja editar ficheros sin preguntar —no hay
#: nadie al otro lado de un `--print`— y **no** concede ejecución.
#: `bypassPermissions` no se usa jamás: hay un test que lo comprueba.
PERMISSION_MODE = "acceptEdits"

#: Formato de salida. `json` da un resultado estructurado en lugar de texto
#: suelto, y sigue pasando por la redacción antes de guardarse.
OUTPUT_FORMAT = "json"


def build_agent_invocation(
    *,
    binary_path: str,
    model: str,
    prompt: str,
    timeout_seconds: int,
    max_budget_usd: float,
    workspace_path: Path,
    project_local_path: Path,
    project_workspace_path: Path,
    worktree: WorktreeEntry,
    execution_branch: str,
    default_branch: str,
) -> AgentInvocation:
    """Invocación completa: `argv` fijo y `cwd` ya comprobado.

    Nada de lo que llega aquí viene del cliente: el binario y el presupuesto son
    configuración validada al arrancar, el modelo sale del catálogo, el prompt lo
    construyó el servidor y las rutas salen del registro.

    Los flags se verificaron contra `claude --help` de la versión instalada antes
    de escribirlos. En particular **`--max-turns` no existe** en la 2.1.x: el
    límite de trabajo se expresa con `--max-budget-usd`.

    `binary_path` es una cadena, no un `Path`, porque tiene que atravesar la capa
    de aplicación y esa capa no puede importar `pathlib` —hay un test estructural
    que lo comprueba—. Que sea absoluta y ejecutable ya se validó al arrancar.
    """
    cwd = resolve_workdir(
        workspace_path=workspace_path,
        project_local_path=project_local_path,
        project_workspace_path=project_workspace_path,
        worktree=worktree,
        execution_branch=execution_branch,
        default_branch=default_branch,
        # El agente trabaja en la raíz del workspace: no hay un subdirectorio de
        # catálogo que aplicar, a diferencia de un comando.
        workdir=".",
    )

    argv = (
        binary_path,
        # No interactivo: imprime y termina. Sin esto se quedaría esperando a una
        # terminal que no existe.
        "--print",
        "--output-format",
        OUTPUT_FORMAT,
        "--model",
        model,
        "--permission-mode",
        PERMISSION_MODE,
        "--tools",
        ",".join(ALLOWED_TOOLS),
        "--allowedTools",
        ",".join(ALLOWED_TOOLS),
        "--disallowedTools",
        ",".join(DISALLOWED_TOOLS),
        # Sin --mcp-config, esto deja la sesión sin ningún servidor MCP.
        "--strict-mcp-config",
        # Sin CLAUDE.md, skills, plugins, hooks, comandos ni agentes propios. No
        # afecta a la autenticación, que es justo lo que lo hace preferible a
        # `--bare` (ver ADR 0010).
        "--safe-mode",
        "--disable-slash-commands",
        # La sesión no se guarda en disco: no deja rastro de la tarea en el HOME
        # de la fábrica ni se puede reanudar por accidente.
        "--no-session-persistence",
        "--max-budget-usd",
        # Formato explícito: str(float) podría dar notación científica para
        # valores extremos, y el flag espera una cantidad legible.
        f"{max_budget_usd:.2f}",
    )

    return AgentInvocation(
        argv=argv,
        cwd=cwd,
        timeout_seconds=timeout_seconds,
        # Por stdin, nunca en argv: `ps` es legible por cualquier proceso.
        prompt=prompt,
    )
