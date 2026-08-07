"""Clave de proyecto.

Vive en su propio módulo porque la usan tanto el catálogo como el Orchestrator,
y tenerla en `execution_plan` obligaba a importar el plan para hablar de un
proyecto.
"""

from __future__ import annotations

from enum import StrEnum


class ProjectKey(StrEnum):
    FACTORY = "factory"
    # Primer proyecto creado desde la propia fábrica (2026-08-07).
    RED_1 = "red-1"
    ERP = "erp"
    TELEMETRY = "telemetry"
