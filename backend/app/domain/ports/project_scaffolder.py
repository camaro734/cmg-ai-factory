"""Puerto que genera el árbol de ficheros de un proyecto nuevo en disco.

Escribe DENTRO de la raíz de scaffolding configurada (`AFA_NEW_PROJECT_SCAFFOLD_ROOT`,
por defecto bajo `/opt/cmg-ai-factory/projects`, una de las raíces donde ya
puede escribir la fábrica). No toca git, no hace commit ni push: eso queda
fuera de este puerto a propósito, igual que `GitPublisher` prohíbe publicar
nada que no sea una rama `ai/*` — el scaffold inicial de un proyecto nuevo cae
en su rama principal, y ningún componente de la plataforma hace push a una
rama principal (ver `domain/ports/git_publisher.py`).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from app.domain.entities.project_scaffold import NewProjectRequest


class ProjectScaffolder(ABC):
    @abstractmethod
    def generate(self, request: NewProjectRequest, *, repository_url: str | None) -> Path:
        """Escribe el scaffold en disco y devuelve la ruta creada.

        `repository_url` es la URL pública del remoto ya creado, si existe, para
        que el `factory.config.yaml` generado la referencie. Nunca lleva
        credenciales: ni aquí, ni en ningún fichero del proyecto generado.

        Debe rechazar con un error si el directorio de destino ya existe: no
        sobrescribe nada.
        """
