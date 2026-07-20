"use client";

import { useEffect, useState } from "react";

import type { Execution, ExecutionListResponse } from "@/types/api";

const STATUS_LABELS: Record<string, string> = {
  pending_approval: "Esperando aprobación",
  ready: "Preparada para ejecutarse",
  preparing_workspace: "Preparando el espacio de trabajo",
  prepared: "En curso",
  cancelled: "Cancelada",
  failed: "Fallida",
};

function statusBadgeClass(status: string): string {
  switch (status) {
    case "cancelled":
    case "failed":
      return "badge badge--risk-high";
    case "prepared":
      return "badge badge--neutral";
    default:
      return "badge badge--neutral";
  }
}

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString("es-ES");
}

interface RecentExecutionsProps {
  onOpen: (executionId: string) => void;
}

/** Sección "Ejecuciones recientes": carga las últimas ejecuciones registradas
 * y permite reabrir su seguimiento sin recordar el identificador. */
export function RecentExecutions({ onOpen }: RecentExecutionsProps) {
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      setLoading(true);
      setError(null);

      try {
        const response = await fetch("/api/executions/recent");
        const result = (await response.json()) as ExecutionListResponse | { error: string };

        if (!response.ok) {
          throw new Error(
            "error" in result
              ? result.error
              : "No se han podido cargar las ejecuciones recientes.",
          );
        }

        if (!cancelled) {
          setExecutions((result as ExecutionListResponse).executions);
        }
      } catch (caught) {
        if (!cancelled) {
          setError(
            caught instanceof Error
              ? caught.message
              : "Ha ocurrido un error al cargar las ejecuciones recientes.",
          );
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    load();

    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section className="panel" aria-labelledby="recent-executions-heading">
      <div className="panel__header">
        <h2 id="recent-executions-heading">Ejecuciones recientes</h2>
        <span className="badge badge--neutral">
          {executions.length} {executions.length === 1 ? "ejecución" : "ejecuciones"}
        </span>
      </div>

      {loading ? (
        <p className="plan-result__hint">Cargando ejecuciones recientes...</p>
      ) : error ? (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      ) : executions.length === 0 ? (
        <p className="project-card__empty">Todavía no hay ninguna ejecución registrada.</p>
      ) : (
        <div className="project-grid">
          {executions.map((execution) => (
            <article className="project-card" key={execution.execution_id}>
              <div className="project-card__header">
                <h3>{execution.project_key}</h3>
                <span className="project-card__key">{execution.execution_id}</span>
              </div>

              <div className="project-card__tags">
                <span className={statusBadgeClass(execution.status)}>
                  {STATUS_LABELS[execution.status] ?? execution.status}
                </span>
                <span className="badge badge--neutral">{execution.branch}</span>
              </div>

              <p className="project-card__empty">{formatDateTime(execution.created_at)}</p>

              <div className="form-actions">
                <button
                  type="button"
                  className="button button--secondary"
                  onClick={() => onOpen(execution.execution_id)}
                >
                  Ver seguimiento
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
