"""Reglas puras del autodespliegue (ADR 0017).

Sin E/S, sin subprocesos, sin reloj: qué fases tiene un despliegue, cómo se
manipulan, y qué cambios del diff obligan a reconstruir el frontend o a migrar la
base de datos. Todo lo que decide si el despliegue puede avanzar vive aquí, para
poder probarlo sin lanzar un proceso.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.entities.deploy import (
    DEPLOY_PHASE_ORDER,
    DeployPhaseName,
    DeployPhaseResult,
    DeployPhaseStatus,
)

#: Prefijos del diff que obligan a reconstruir el frontend o a migrar. Se miran
#: sobre rutas relativas al repo (lo que devuelve `git diff --name-only`).
FRONTEND_PREFIX = "frontend/"
MIGRATIONS_PREFIX = "backend/alembic/versions/"


def initial_phases() -> tuple[DeployPhaseResult, ...]:
    """Todas las fases en `pending`: el estado con el que nace un despliegue."""
    return tuple(
        DeployPhaseResult(name=nombre, status=DeployPhaseStatus.PENDING)
        for nombre in DEPLOY_PHASE_ORDER
    )


def with_phase(
    phases: tuple[DeployPhaseResult, ...],
    name: DeployPhaseName,
    status: DeployPhaseStatus,
    *,
    detail: str | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> tuple[DeployPhaseResult, ...]:
    """Devuelve las fases con una reemplazada. Conserva `started_at` si no se aporta."""
    nuevas: list[DeployPhaseResult] = []
    for fase in phases:
        if fase.name is not name:
            nuevas.append(fase)
            continue
        nuevas.append(
            DeployPhaseResult(
                name=name,
                status=status,
                detail=detail if detail is not None else fase.detail,
                started_at=started_at if started_at is not None else fase.started_at,
                finished_at=finished_at,
            )
        )
    return tuple(nuevas)


def skip_remaining(
    phases: tuple[DeployPhaseResult, ...], *, after: DeployPhaseName
) -> tuple[DeployPhaseResult, ...]:
    """Marca `skipped` las fases posteriores a `after` que sigan pendientes."""
    indice = DEPLOY_PHASE_ORDER.index(after)
    posteriores = set(DEPLOY_PHASE_ORDER[indice + 1 :])
    return tuple(
        DeployPhaseResult(name=fase.name, status=DeployPhaseStatus.SKIPPED)
        if fase.name in posteriores and fase.status is DeployPhaseStatus.PENDING
        else fase
        for fase in phases
    )


def _changed_paths(raw: str) -> tuple[str, ...]:
    return tuple(linea.strip() for linea in raw.splitlines() if linea.strip())


def frontend_changed(changed_files: str) -> bool:
    """True si el diff tocó `frontend/`: hay que reconstruir el frontend."""
    return any(path.startswith(FRONTEND_PREFIX) for path in _changed_paths(changed_files))


def migrations_changed(changed_files: str) -> bool:
    """True si el diff añadió o tocó una migración de Alembic."""
    return any(path.startswith(MIGRATIONS_PREFIX) for path in _changed_paths(changed_files))
