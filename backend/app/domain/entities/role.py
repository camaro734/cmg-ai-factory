"""Roles y permisos.

Solo se declaran los permisos que ya tienen una comprobación implementada.
Un permiso declarado sin comprobación invita a concederlo creyendo que protege
algo, y no protege nada: `APPROVE_PLAN` y `MANAGE_PLATFORM` están descritos en
docs/adr/0005-autenticacion-api-keys.md y se añadirán cuando exista el flujo que
deben proteger.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    OPERATOR = "operator"
    VIEWER = "viewer"


class Permission(StrEnum):
    READ_PROJECTS = "read:projects"
    READ_PROJECT_STATUS = "read:project_status"
    READ_PROJECT_COMMANDS = "read:project_commands"
    CREATE_PLAN = "create:plan"
    READ_WORKSPACES = "read:workspaces"
    CREATE_WORKSPACE = "create:workspace"
    DELETE_WORKSPACE = "delete:workspace"
    # Execution Engine (ADR 0008). Cada acción sensible tiene su propio permiso:
    # preparar un workspace no es lo mismo que registrar una ejecución, y
    # aprobar no es lo mismo que cancelar. Reutilizar un permiso para dos actos
    # distintos impide retirar uno sin retirar el otro.
    READ_EXECUTIONS = "read:executions"
    CREATE_EXECUTION = "create:execution"
    APPROVE_EXECUTION = "approve:execution"
    PREPARE_EXECUTION = "prepare:execution"
    CANCEL_EXECUTION = "cancel:execution"
    # Command Runner (ADR 0009). Lanzar un comando ejecuta código del proyecto
    # dentro de un workspace; leer el resultado no ejecuta nada. Son dos actos
    # distintos y por eso son dos permisos, no uno compartido.
    READ_COMMAND_RUNS = "read:command_runs"
    RUN_COMMAND = "run:command"
    # Claude Code Adapter (ADR 0010). Mismo criterio que el Command Runner, y por
    # una razón más fuerte: lanzar un agente **modifica ficheros** del proyecto,
    # mientras que leer el resultado no modifica nada.
    READ_AGENT_RUNS = "read:agent_runs"
    RUN_AGENT = "run:agent"
    # Entrega / Pull Request (ADR 0011). Publicar los cambios de una ejecución
    # —commit, push y abrir un Pull Request— es un acto distinto de lanzar el
    # agente: escribe en el historial y en el remoto, así que tiene su propio
    # permiso y queda reservado a administración.
    RUN_DELIVERY = "run:delivery"
    # Autodespliegue (ADR 0017). Desplegar reconstruye y REINICIA los servicios
    # de la máquina: es un acto distinto de entregar (abrir un Pull Request), y
    # reutilizar `run:delivery` impediría retirar uno sin retirar el otro —
    # justo lo que la regla de este módulo prohíbe. La aprobación de un clic
    # sigue bajo `run:delivery` porque su acto es fusionar el Pull Request; el
    # autodespliegue que encadena es consecuencia documentada de esa decisión.
    DEPLOY_PLATFORM = "deploy:platform"
    # Revisor automático de Pull Requests (IA). Solo lectura: la revisión se
    # genera sola, dentro de la Entrega. Mismo criterio que
    # READ_AGENT_RUNS/READ_COMMAND_RUNS: consultarla no ejecuta ni modifica nada.
    READ_PR_REVIEWS = "read:pr_reviews"
    # Proveedores de IA (administración). Acceso exclusivo de administración:
    # esta pantalla toca credenciales de terceros, aunque nunca las devuelva.
    # Leer el estado (activado, configurado, resultado de la última prueba) es
    # un acto distinto de escribir (guardar ajustes, rotar o borrar una
    # credencial, probar la conexión): el primero no toca ni el cofre ni el
    # proveedor externo, el segundo sí.
    READ_AI_PROVIDERS = "read:ai_providers"
    MANAGE_AI_PROVIDERS = "manage:ai_providers"
    # Gobernanza de bloqueos (ADR 0016). Resolver un plan bloqueado —ver las
    # opciones de resolución y desbloquear un caso frontera con justificación—
    # es un acto de administración: abre una vía, estrecha y auditada, por la que
    # una tarea antes bloqueada llega a ejecutarse. Reservado a administración.
    UNBLOCK_PLAN = "unblock:plan"
    # Plantilla de equipo editable (ADR 0018). Leer la plantilla —qué rol usa qué
    # proveedor y modelo— no es lo mismo que reasignarla: lo primero solo consulta
    # el catálogo cargado, lo segundo persiste una reasignación en `state/`
    # (ADR 0021), recarga el catálogo en caliente y queda auditado. Por eso son
    # dos permisos. Gestionar es
    # exclusivo de administración; leer lo tienen operador y administración (el
    # viewer se mantiene mínimo: solo proyectos).
    READ_TEAM = "read:team"
    MANAGE_TEAM = "manage:team"
    # Creación de proyectos nuevos desde cero: escribe un scaffold en disco y
    # puede crear un repositorio remoto. Exclusivo de administración, igual que
    # RUN_DELIVERY y DEPLOY_PLATFORM: es un acto que toca el sistema de
    # ficheros de la fábrica y, si hay cofre configurado, la forja externa.
    # Consultar lo ya creado es de solo lectura y lo tiene también operador.
    READ_PROJECT_CREATIONS = "read:project_creations"
    CREATE_PROJECT = "create:project"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset(
        {
            Permission.READ_PROJECTS,
        }
    ),
    Role.OPERATOR: frozenset(
        {
            Permission.READ_PROJECTS,
            Permission.READ_PROJECT_STATUS,
            Permission.CREATE_PLAN,
            # Consultar workspaces sí; crearlos o borrarlos escribe en un
            # repositorio, y eso queda reservado a administración.
            Permission.READ_WORKSPACES,
            # Consultar ejecuciones sí; crear, aprobar, preparar y cancelar no.
            Permission.READ_EXECUTIONS,
            # Consultar resultados de comandos sí; lanzarlos no: eso ejecuta
            # código del proyecto.
            Permission.READ_COMMAND_RUNS,
            # Consultar lo que hizo un agente sí; lanzarlo no: eso modifica
            # ficheros del proyecto.
            Permission.READ_AGENT_RUNS,
            # Consultar la revisión automática de un Pull Request sí: es de
            # solo lectura y no publica nada en GitHub.
            Permission.READ_PR_REVIEWS,
            # Consultar la plantilla del equipo (solo lectura).
            Permission.READ_TEAM,
            # Consultar qué proyectos se han creado desde la fábrica (solo lectura).
            Permission.READ_PROJECT_CREATIONS,
        }
    ),
    Role.ADMIN: frozenset(
        {
            Permission.READ_PROJECTS,
            Permission.READ_PROJECT_STATUS,
            # Los comandos revelan cómo se construye y prueba cada proyecto:
            # solo administración.
            Permission.READ_PROJECT_COMMANDS,
            Permission.CREATE_PLAN,
            Permission.READ_WORKSPACES,
            Permission.CREATE_WORKSPACE,
            Permission.DELETE_WORKSPACE,
            Permission.READ_EXECUTIONS,
            Permission.CREATE_EXECUTION,
            Permission.APPROVE_EXECUTION,
            Permission.PREPARE_EXECUTION,
            Permission.CANCEL_EXECUTION,
            Permission.READ_COMMAND_RUNS,
            Permission.RUN_COMMAND,
            Permission.READ_AGENT_RUNS,
            Permission.RUN_AGENT,
            # Solo administración entrega: commit, push y abrir el Pull Request.
            Permission.RUN_DELIVERY,
            # Y solo administración despliega: reconstruye y reinicia servicios.
            Permission.DEPLOY_PLATFORM,
            Permission.READ_PR_REVIEWS,
            # Proveedores de IA: exclusivo de administración, lectura y escritura.
            Permission.READ_AI_PROVIDERS,
            Permission.MANAGE_AI_PROVIDERS,
            # Gobernanza de bloqueos: resolver y desbloquear planes (ADR 0016).
            Permission.UNBLOCK_PLAN,
            # Plantilla de equipo (ADR 0018): leer y reasignar roles.
            Permission.READ_TEAM,
            Permission.MANAGE_TEAM,
            # Creación de proyectos nuevos: leer y crear.
            Permission.READ_PROJECT_CREATIONS,
            Permission.CREATE_PROJECT,
        }
    ),
}
