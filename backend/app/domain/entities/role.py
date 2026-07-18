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
        }
    ),
}
