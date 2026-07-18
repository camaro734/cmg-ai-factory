"""Política de seguridad de los comandos del catálogo.

Los comandos se almacenan como listas de argumentos y **no se ejecutan en este
hito**. Esta política existe igualmente porque el catálogo se edita a mano y un
comando peligroso no debería llegar siquiera a estar declarado.

Función pura: sin E/S, sin subprocesos, sin red.
"""

from __future__ import annotations

import re

from app.domain.entities.project_command import ProjectCommand
from app.domain.exceptions import DomainValidationError

# Metacaracteres de shell. No hay shell de por medio, pero su presencia delata
# un comando escrito como cadena y troceado mal.
SHELL_METACHARACTERS = frozenset(";|&$`(){}<>*?!\n\r\t")

FORBIDDEN_BINARIES = frozenset(
    {
        "sudo",
        "su",
        "doas",
        "pkexec",
        "rm",
        "rmdir",
        "dd",
        "mkfs",
        "shred",
        "truncate",
        "chmod",
        "chown",
        "chgrp",
        "kill",
        "killall",
        "pkill",
        "reboot",
        "shutdown",
        "curl",
        "wget",
        "nc",
        "ncat",
        "ssh",
        "scp",
        "rsync",
        "telnet",
        "eval",
        "exec",
        "source",
        "bash",
        "sh",
        "zsh",
    }
)

# Subcomandos de git que escriben o salen a la red.
FORBIDDEN_GIT_SUBCOMMANDS = frozenset(
    {
        "push",
        "pull",
        "fetch",
        "clone",
        "remote",
        "reset",
        "clean",
        "checkout",
        "switch",
        "merge",
        "rebase",
        "commit",
        "am",
        "apply",
        "cherry-pick",
        "revert",
        "gc",
        "prune",
        "worktree",
        "submodule",
    }
)

SECRET_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=(?!$)", re.ASCII)
SECRET_HINT = re.compile(r"(?i)(key|token|password|passwd|secret|credential)")
ENV_SUBSTITUTION = re.compile(r"\$\w|\$\{")


def validate_command(command: ProjectCommand) -> None:
    """Lanza DomainValidationError si el comando no cumple la política."""
    binary = command.argv[0]

    if binary.lower() in FORBIDDEN_BINARIES:
        raise DomainValidationError(f"El comando '{command.name}' usa un binario prohibido.")

    if binary.startswith("/") or binary.startswith("~"):
        raise DomainValidationError(
            f"El comando '{command.name}' usa una ruta absoluta; declara solo el binario."
        )

    if (
        binary == "git"
        and len(command.argv) > 1
        and command.argv[1].lower() in FORBIDDEN_GIT_SUBCOMMANDS
    ):
        raise DomainValidationError(
            f"El comando '{command.name}' usa un subcomando de git que escribe o usa red."
        )

    for token in command.argv:
        # Las comprobaciones específicas van antes que la genérica de
        # metacaracteres: '$VAR' contiene '$', y decir "interpola variables" es
        # más útil que "contiene metacaracteres".
        if ENV_SUBSTITUTION.search(token):
            raise DomainValidationError(
                f"El comando '{command.name}' interpola variables de entorno."
            )

        if any(character in SHELL_METACHARACTERS for character in token):
            raise DomainValidationError(
                f"El comando '{command.name}' contiene metacaracteres de shell; "
                "declara cada argumento por separado."
            )

        if SECRET_ASSIGNMENT.match(token) and SECRET_HINT.search(token):
            # El mensaje no repite el token: podría contener el propio secreto.
            raise DomainValidationError(
                f"El comando '{command.name}' incrusta lo que parece un secreto."
            )

    for token in command.argv[1:]:
        if token.startswith("/"):
            raise DomainValidationError(
                f"El comando '{command.name}' usa una ruta absoluta como argumento."
            )
