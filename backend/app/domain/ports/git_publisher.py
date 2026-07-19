"""Puerto de publicación de una rama de trabajo.

Contrato de las **únicas** operaciones de git que escriben hacia el historial y
el remoto en toda la plataforma: `git add` + `commit` de una rama `ai/*`, y su
`push` al remoto. Deliberadamente **separado** de `WorkspaceGit`, cuyo contrato
prohíbe commit y push: quien tenga un `WorkspaceGit` no puede publicar nada, y
mezclar ambas capacidades en un solo puerto haría imposible razonar sobre eso.

Restricciones que toda implementación debe respetar, como defensa en profundidad
sobre las que ya impone el caso de uso:

- **Nunca** se hace `push` a la rama principal ni a ninguna rama que no sea
  `ai/*`. `push_branch` rechaza cualquier otra.
- No hay `merge`, ni `rebase`, ni `reset`, ni `push --force`: publicar no es
  fusionar. La aprobación final del Pull Request es siempre de una persona.
- Los mensajes de error los escribe la implementación **sin** incluir el
  `stderr` de git ni rutas absolutas: se muestran al cliente.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.domain.entities.ai_branch import AI_BRANCH_PREFIX


class GitPublishError(Exception):
    """Una operación de publicación falló.

    Quien lo traduce a HTTP responde 409: no es un fallo del servidor sino un "el
    estado actual no permite publicar". El mensaje está escrito a mano y no lleva
    stderr de git ni rutas.
    """


def is_publishable_branch(branch: str) -> bool:
    """True si la rama puede publicarse: solo ramas `ai/*`.

    Vive en el puerto —y no solo en el caso de uso— para que toda implementación
    comparta exactamente la misma definición de "rama publicable" y la pueda
    comprobar antes de tocar nada.
    """
    return branch.startswith(AI_BRANCH_PREFIX)


class GitPublisher(ABC):
    name: str

    @abstractmethod
    def commit_all(self, *, workspace_path: Path, branch: str, message: str) -> str:
        """`git add -A` + `git commit` en el workspace. Devuelve el hash corto.

        Se asume que `workspace_path` es un workspace gestionado en la rama
        `ai/*` de la ejecución: el caso de uso lo comprueba antes. La
        implementación no interpola nada en `message`: lo usa tal cual.

        Lanza `GitPublishError` si no hay nada que confirmar o si git falla.
        """

    @abstractmethod
    def push_branch(self, *, repository: Path, branch: str) -> None:
        """Sube la rama `ai/*` al remoto `origin`. Nunca la rama principal.

        Debe rechazar con `GitPublishError` cualquier rama que no sea `ai/*`
        (ver `is_publishable_branch`), incluso si el caso de uso ya lo comprobó:
        que no se pueda hacer `push` a `main` no debe depender de una sola capa.

        Sin `--force`: reescribir el remoto no es parte de publicar.
        """
