"""Importa el estado JSON de `state/` a PostgreSQL (ADR 0012).

Se ejecuta **a mano**, una sola vez, al adoptar Postgres. Es **idempotente**:
volver a ejecutarlo no crea duplicados ni falla. Un registro que ya existe en la
base de datos se deja intacto (no se sobrescribe con el JSON), de modo que un
segundo pase tras haber empezado a usar Postgres no pisa datos más nuevos.

Uso:

    # En el servidor, con el mismo entorno que la aplicación (infra/.env):
    #   - AFA_DATABASE_URL declarada (destino)
    #   - AFA_API_KEYS declarada (Settings la exige para construirse)
    # y con el esquema ya creado:
    cd backend && uv run alembic upgrade head
    cd backend && uv run python -m scripts.import_state_to_postgres

Origen: los directorios JSON de `state/` que declara la configuración
(`AFA_*_STATE_PATH`, con sus valores por defecto bajo /opt/cmg-ai-factory/state).
Destino: las tablas creadas por la migración inicial.

Qué NO hace: no borra el JSON de origen (se conserva como respaldo hasta que se
decida retirarlo), no toca las credenciales cifradas del cofre (viven en
ficheros, nunca en base de datos) ni los almacenes fuera de alcance
(command_runs, deliveries, pr_reviews), que siguen en JSON.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, load_settings
from app.domain.entities.ai_provider import AIProviderId
from app.domain.ports.ai_provider_audit_log import (
    AIProviderAuditAction,
    AIProviderAuditEntry,
)
from app.infrastructure.db.engine import build_session_factory, create_db_engine
from app.infrastructure.state.json_agent_run_registry import JsonAgentRunRegistry
from app.infrastructure.state.json_ai_provider_audit_log import JsonAIProviderAuditLog
from app.infrastructure.state.json_ai_provider_registry import JsonAIProviderRegistry
from app.infrastructure.state.json_execution_registry import JsonExecutionRegistry
from app.infrastructure.state.json_workspace_registry import JsonWorkspaceRegistry
from app.infrastructure.state.postgres_agent_run_registry import PostgresAgentRunRegistry
from app.infrastructure.state.postgres_ai_provider_audit_log import PostgresAIProviderAuditLog
from app.infrastructure.state.postgres_ai_provider_registry import PostgresAIProviderRegistry
from app.infrastructure.state.postgres_execution_registry import PostgresExecutionRegistry
from app.infrastructure.state.postgres_workspace_registry import PostgresWorkspaceRegistry

# Clave natural de una línea de auditoría, usada para no duplicarla en un segundo
# pase (la auditoría es de solo-añadir y no tiene id propio por entrada).
AuditKey = tuple[datetime, str, AIProviderId, AIProviderAuditAction, str]


@dataclass
class Tally:
    imported: int = 0
    skipped: int = 0

    def line(self, store: str) -> str:
        return f"  {store:<22} importados={self.imported:<5} ya_existían={self.skipped}"


def _import_executions(settings: Settings, session_factory: sessionmaker[Session]) -> Tally:
    origen = JsonExecutionRegistry(settings.execution_state_path)
    destino = PostgresExecutionRegistry(session_factory)
    tally = Tally()
    for record in origen.list_all():
        if destino.get(record.execution_id) is not None:
            tally.skipped += 1
            continue
        destino.save_new(record)
        tally.imported += 1
    return tally


def _import_agent_runs(settings: Settings, session_factory: sessionmaker[Session]) -> Tally:
    origen = JsonAgentRunRegistry(settings.agent_run_state_path)
    destino = PostgresAgentRunRegistry(session_factory)
    tally = Tally()
    for record in origen.list_all():
        if destino.get(record.agent_run_id) is not None:
            tally.skipped += 1
            continue
        destino.save_new(record)
        tally.imported += 1
    return tally


def _import_workspaces(settings: Settings, session_factory: sessionmaker[Session]) -> Tally:
    origen = JsonWorkspaceRegistry(settings.workspace_state_path)
    destino = PostgresWorkspaceRegistry(session_factory)
    tally = Tally()
    for record in origen.list_all():
        if destino.get(record.workspace_id) is not None:
            tally.skipped += 1
            continue
        destino.save(record)
        tally.imported += 1
    return tally


def _import_ai_providers(settings: Settings, session_factory: sessionmaker[Session]) -> Tally:
    origen = JsonAIProviderRegistry(settings.ai_provider_state_path)
    destino = PostgresAIProviderRegistry(session_factory)
    tally = Tally()
    for settings_row in origen.list_all():
        if destino.get(settings_row.provider_id) is not None:
            tally.skipped += 1
            continue
        destino.save(settings_row)
        tally.imported += 1
    return tally


def _import_ai_provider_audit(settings: Settings, session_factory: sessionmaker[Session]) -> Tally:
    """La auditoría es de solo-añadir y sin identificador natural por línea.

    Para no duplicar en un segundo pase, se importa solo lo que no esté ya
    presente con la MISMA tupla (instante, actor, proveedor, acción, resultado).
    Dos entradas legítimamente idénticas al microsegundo se colapsarían en una;
    es un caso irreal en la práctica y preferible a duplicar todo el histórico.
    """
    origen = JsonAIProviderAuditLog(settings.ai_provider_audit_log_path)
    destino = PostgresAIProviderAuditLog(session_factory)

    def key(entry: AIProviderAuditEntry) -> AuditKey:
        return (
            entry.occurred_at,
            entry.actor,
            entry.provider_id,
            entry.action,
            entry.outcome,
        )

    ya_presentes = {key(e) for e in destino.list_all()}
    tally = Tally()
    for entry in origen.list_all():
        if key(entry) in ya_presentes:
            tally.skipped += 1
            continue
        destino.record(entry)
        ya_presentes.add(key(entry))
        tally.imported += 1
    return tally


def main() -> int:
    settings = load_settings()
    if settings.database_url is None:
        print(
            "ERROR: AFA_DATABASE_URL no está declarada. Este script importa HACIA "
            "PostgreSQL; declara la URL de destino antes de ejecutarlo.",
            file=sys.stderr,
        )
        return 2

    engine = create_db_engine(settings.database_url.get_secret_value())
    session_factory = build_session_factory(engine)

    print("Importando estado JSON -> PostgreSQL (idempotente)...")
    try:
        resultados = {
            "executions": _import_executions(settings, session_factory),
            "agent_runs": _import_agent_runs(settings, session_factory),
            "workspaces": _import_workspaces(settings, session_factory),
            "ai_provider_settings": _import_ai_providers(settings, session_factory),
            "ai_provider_audit": _import_ai_provider_audit(settings, session_factory),
        }
    except Exception as exc:  # noqa: BLE001 - un ops script informa y sale
        print(
            f"ERROR durante la importación: {type(exc).__name__}: {exc}\n"
            "¿Creaste el esquema antes? Ejecuta `uv run alembic upgrade head`.",
            file=sys.stderr,
        )
        engine.dispose()
        return 1

    for store, tally in resultados.items():
        print(tally.line(store))

    total = sum(t.imported for t in resultados.values())
    print(f"Hecho. {total} registro(s) nuevo(s) importado(s).")
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
