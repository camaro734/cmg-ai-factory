"""Auditoría de Proveedores de IA: un fichero JSON Lines por proveedor, en modo
añadir. Cada línea es una entrada inmutable; nada se reescribe ni se borra.

Directorio a 0700, fichero a 0600 — igual que el resto del estado de la
fábrica. No hace falta escritura atómica por entrada: `open(..., "a")` en un
sistema de ficheros POSIX ya garantiza que una escritura de una sola línea no
se entrelaza con otra.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from app.core.logging import get_logger
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
    AIProviderAuditLog,
)

logger = get_logger(__name__)

DIRECTORY_MODE = 0o700
FILE_MODE = 0o600


class JsonAIProviderAuditLog(AIProviderAuditLog):
    def __init__(self, root: Path) -> None:
        self._root = root

    def record(self, entry: AIProviderAuditEntry) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=DIRECTORY_MODE)

        path = self._path_for(entry.provider_id)
        existed = path.exists()

        linea = json.dumps(
            {
                "occurred_at": entry.occurred_at.isoformat(),
                "actor": entry.actor,
                "provider_id": entry.provider_id.value,
                "action": entry.action.value,
                "outcome": entry.outcome,
            },
            ensure_ascii=False,
        )

        with path.open("a", encoding="utf-8") as fichero:
            fichero.write(linea + "\n")

        if not existed:
            os.chmod(path, FILE_MODE)

    def list_all(self, provider_id: AIProviderId | None = None) -> tuple[AIProviderAuditEntry, ...]:
        if not self._root.is_dir():
            return ()

        rutas = (
            [self._path_for(provider_id)]
            if provider_id is not None
            else sorted(self._root.glob("*.jsonl"))
        )

        entradas: list[AIProviderAuditEntry] = []
        for ruta in rutas:
            entradas.extend(self._read(ruta))

        return tuple(sorted(entradas, key=lambda entrada: entrada.occurred_at))

    # --- Interno ------------------------------------------------------------

    def _path_for(self, provider_id: AIProviderId) -> Path:
        return self._root / f"{provider_id.value}.jsonl"

    def _read(self, path: Path) -> list[AIProviderAuditEntry]:
        try:
            lineas = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        except OSError:
            logger.warning("auditoria_de_proveedor_ilegible", file=path.name)
            return []

        entradas: list[AIProviderAuditEntry] = []
        for linea in lineas:
            if not linea.strip():
                continue
            try:
                datos = json.loads(linea)
                entradas.append(
                    AIProviderAuditEntry(
                        occurred_at=datetime.fromisoformat(str(datos["occurred_at"])),
                        actor=str(datos["actor"]),
                        provider_id=AIProviderId(str(datos["provider_id"])),
                        action=AIProviderAuditAction(str(datos["action"])),
                        outcome=str(datos["outcome"]),
                    )
                )
            except (KeyError, ValueError, json.JSONDecodeError):
                logger.warning("entrada_de_auditoria_invalida", file=path.name)
                continue

        return entradas
