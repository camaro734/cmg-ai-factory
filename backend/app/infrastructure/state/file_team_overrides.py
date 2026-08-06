"""Reasignaciones de la plantilla de equipo, fuera del árbol desplegable (ADR 0021).

La reasignación desde el panel (ADR 0018) escribía `provider` y `model` en el
propio `agents/<rol>/agent.yaml`, un fichero VERSIONADO dentro del checkout que
el autodespliegue actualiza con `git merge --ff-only` (ADR 0017). Eso dejaba el
árbol de producción sucio y, en cuanto el mismo fichero cambiara en `main`, el
merge abortaría y el despliegue fallaría con `PULL_FAILED`.

Este adaptador guarda esas reasignaciones donde vive el resto del estado en
caliente: un único fichero JSON bajo `state/`, con la misma escritura atómica
(temporal en el mismo directorio + `os.replace`), directorio a 0700 y fichero a
0600 que usan los registros JSON de la fábrica. Los `agent.yaml` vuelven a ser
solo la plantilla base versionada; el catálogo aplica estas reasignaciones por
encima al cargar.

Un fichero ilegible o ajeno se trata como "sin reasignaciones" con un aviso en
el log, nunca como un error que impida arrancar: es estado de runtime, y el
catálogo base versionado siempre es un punto de partida válido.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.agent import AgentRole
from app.infrastructure.config_files.yaml_agent_catalog import TeamOverride
from app.infrastructure.state.json_records import (
    MANAGED_BY,
    read_json_record,
    write_json_record,
)

logger = get_logger(__name__)

RECORD_VERSION = 1


class FileTeamOverrides:
    def __init__(self, path: Path) -> None:
        # El directorio NO se crea aquí: construir la aplicación no debe tener
        # efectos en el disco. Se crea al primer guardado.
        self._path = path

    def load(self) -> dict[AgentRole, TeamOverride]:
        """Las reasignaciones vigentes. Entradas ilegibles o con un rol
        desconocido se descartan con un aviso: nunca rompen la carga."""
        datos = self._read_record()
        if datos is None:
            return {}

        overrides: dict[AgentRole, TeamOverride] = {}
        entradas = datos.get("overrides")
        if not isinstance(entradas, dict):
            logger.warning("reasignaciones_de_equipo_ilegibles", path=str(self._path))
            return {}
        for nombre, entrada in entradas.items():
            try:
                role = AgentRole(nombre)
                provider = str(entrada["provider"])
                model = str(entrada["model"])
            except (KeyError, TypeError, ValueError):
                logger.warning("reasignacion_de_equipo_ilegible", role=str(nombre))
                continue
            overrides[role] = TeamOverride(provider=provider, model=model)
        return overrides

    def replace_all(self, overrides: dict[AgentRole, TeamOverride], *, now: datetime) -> None:
        """Sustituye el fichero entero de forma atómica. Es la única escritura:
        tanto reasignar como revertir escriben el mapa completo."""
        write_json_record(
            self._path.parent,
            self._path,
            {
                "managed_by": MANAGED_BY,
                "version": RECORD_VERSION,
                "updated_at": now.isoformat(),
                "overrides": {
                    role.value: {"provider": o.provider, "model": o.model}
                    for role, o in sorted(overrides.items(), key=lambda par: par[0].value)
                },
            },
        )

    def _read_record(self) -> dict[str, object] | None:
        return read_json_record(self._path, log_label="reasignaciones_de_equipo")
