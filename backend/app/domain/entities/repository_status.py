"""Estado básico de un repositorio local.

Solo lectura, y sin red. Cuando algo no puede determinarse —por ejemplo
`ahead`/`behind` sin referencia remota local— el campo queda a `None` y se anota
un warning. Nunca se lanza una excepción: no saber el estado es información
legítima, no un fallo del servidor.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RepositoryStatus:
    exists: bool
    is_git_repository: bool
    default_branch: str
    current_branch: str | None = None
    is_clean: bool | None = None
    ahead: int | None = None
    behind: int | None = None
    remote_matches_catalog: bool | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_on_default_branch(self) -> bool | None:
        if self.current_branch is None:
            return None
        return self.current_branch == self.default_branch
