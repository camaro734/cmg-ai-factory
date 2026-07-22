"""Auditoría de gobernanza en un fichero JSON Lines, en modo añadir (ADR 0016).

Un único fichero `governance.jsonl`: cada línea es una entrada inmutable; nada se
reescribe ni se borra. Directorio a 0700, fichero a 0600, igual que el resto del
estado de la fábrica. `open(..., "a")` en POSIX garantiza que una escritura de una
sola línea no se entrelaza con otra.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.ports.governance_audit_log import (
    GovernanceAction,
    GovernanceAuditEntry,
    GovernanceAuditLog,
)

logger = get_logger(__name__)

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600
FILE_NAME = "governance.jsonl"


class JsonGovernanceAuditLog(GovernanceAuditLog):
    def __init__(self, root: Path) -> None:
        self._root = root

    def record(self, entry: GovernanceAuditEntry) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)
        path = self._root / FILE_NAME
        existed = path.exists()

        linea = json.dumps(
            {
                "occurred_at": entry.occurred_at.isoformat(),
                "actor": entry.actor,
                "action": entry.action.value,
                "description_digest": entry.description_digest,
                "classification_rule": entry.classification_rule,
                "block_category": entry.block_category,
                "options_offered": list(entry.options_offered),
                "chosen_option": entry.chosen_option,
                "outcome": entry.outcome,
            },
            ensure_ascii=False,
        )
        with path.open("a", encoding="utf-8") as fichero:
            fichero.write(linea + "\n")

        if not existed:
            os.chmod(path, FILE_MODE)

    def list_all(self) -> tuple[GovernanceAuditEntry, ...]:
        path = self._root / FILE_NAME
        try:
            lineas = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return ()
        except OSError:
            logger.warning("auditoria_de_gobernanza_ilegible")
            return ()

        entradas: list[GovernanceAuditEntry] = []
        for linea in lineas:
            if not linea.strip():
                continue
            try:
                datos = json.loads(linea)
                entradas.append(
                    GovernanceAuditEntry(
                        occurred_at=datetime.fromisoformat(str(datos["occurred_at"])),
                        actor=str(datos["actor"]),
                        action=GovernanceAction(str(datos["action"])),
                        description_digest=str(datos["description_digest"]),
                        classification_rule=str(datos["classification_rule"]),
                        block_category=(
                            None
                            if datos.get("block_category") is None
                            else str(datos["block_category"])
                        ),
                        options_offered=tuple(str(o) for o in datos.get("options_offered", ())),
                        chosen_option=(
                            None
                            if datos.get("chosen_option") is None
                            else str(datos["chosen_option"])
                        ),
                        outcome=str(datos["outcome"]),
                    )
                )
            except (KeyError, ValueError, json.JSONDecodeError):
                logger.warning("entrada_de_gobernanza_invalida")
                continue

        return tuple(sorted(entradas, key=lambda entrada: entrada.occurred_at))
