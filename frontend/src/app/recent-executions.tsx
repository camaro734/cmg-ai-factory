"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { formatDateTime, formatDuration, truncateMiddle } from "@/lib/format";
import type { RecentExecutionListResponse, RecentExecutionSummary } from "@/types/api";

const POLL_INTERVAL_MS = 5000;

const STATUS_LABELS: Record<string, string> = {
  pending_approval: "Esperando aprobación",
  ready: "Preparada para ejecutarse",
  preparing_workspace: "Preparando workspace",
  prepared: "En curso",
  cancelled: "Cancelada",
  failed: "Fallida",
};

const PHASE_LABELS: Record<string, string> = {
  pending: "Preparando workspace",
  waiting_approval: "Esperando aprobación",
  preparing_workspace: "Preparando workspace",
  running_agent: "Ejecutando agente",
  verifying: "Verificando",
  committing: "Creando commit",
  publishing_branch: "Publicando rama",
  opening_pull_request: "Abriendo Pull Request",
  completed: "Completada",
  failed: "Fallida",
};

/** Estados/fases que ya no cambian: si todas las ejecuciones visibles están
 * en uno de estos, deja de tener sentido seguir refrescando la tabla. */
const TERMINAL_STATUSES = new Set(["cancelled", "failed"]);
const TERMINAL_PHASES = new Set(["completed", "failed"]);

function isTerminal(execution: RecentExecutionSummary): boolean {
  if (execution.phase) {
    return TERMINAL_PHASES.has(execution.phase);
  }
  return TERMINAL_STATUSES.has(execution.status);
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "cancelled":
    case "failed":
      return "badge badge--risk-high";
    default:
      return "badge badge--neutral";
  }
}

function phaseBadgeClass(phase: string | null): string {
  if (phase === "completed") {
    return "badge badge--risk-low";
  }
  if (phase === "failed") {
    return "badge badge--risk-high";
  }
  return "badge badge--neutral";
}

interface RecentExecutionsProps {
  onOpen: (executionId: string) => void;
}

/** Sección "Ejecuciones recientes": tabla compacta con las últimas
 * ejecuciones registradas, que se refresca sola cada cinco segundos mientras
 * alguna siga activa, y permite reabrir su seguimiento sin recordar el
 * identificador. */
export function RecentExecutions({ onOpen }: RecentExecutionsProps) {
  const [executions, setExecutions] = useState<RecentExecutionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const executionsRef = useRef<RecentExecutionSummary[]>([]);

  const load = useCallback(async (isFirstLoad: boolean) => {
    if (isFirstLoad) {
      setLoading(true);
    }
    setError(null);

    try {
      const response = await fetch("/api/executions/recent");
      const result = (await response.json()) as RecentExecutionListResponse | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se han podido cargar las ejecuciones recientes.",
        );
      }

      const list = (result as RecentExecutionListResponse).executions;
      executionsRef.current = list;
      setExecutions(list);
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : "Ha ocurrido un error al cargar las ejecuciones recientes.",
      );
    } finally {
      if (isFirstLoad) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;

    async function poll(isFirstLoad: boolean) {
      if (cancelled) {
        return;
      }
      await load(isFirstLoad);
      const stillActive = executionsRef.current.some((execution) => !isTerminal(execution));
      if (!cancelled && !stillActive && timer) {
        clearInterval(timer);
        timer = null;
      }
    }

    poll(true);
    timer = setInterval(() => poll(false), POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      if (timer) {
        clearInterval(timer);
      }
    };
  }, [load]);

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
        <div className="table-scroll">
          <table className="compact-table">
            <thead>
              <tr>
                <th scope="col">Proyecto</th>
                <th scope="col">Estado</th>
                <th scope="col">Fase</th>
                <th scope="col">Duración</th>
                <th scope="col">Fecha</th>
                <th scope="col">Modelo</th>
                <th scope="col">Acción</th>
              </tr>
            </thead>
            <tbody>
              {executions.map((execution) => (
                <tr key={execution.execution_id}>
                  <td>
                    <div className="compact-table__primary">{execution.project_key}</div>
                    <div
                      className="compact-table__secondary"
                      title={execution.execution_id}
                    >
                      {truncateMiddle(execution.execution_id)}
                    </div>
                    <div className="compact-table__secondary" title={execution.branch}>
                      {truncateMiddle(execution.branch)}
                    </div>
                  </td>
                  <td>
                    <span className={statusBadgeClass(execution.status)}>
                      {STATUS_LABELS[execution.status] ?? execution.status}
                    </span>
                  </td>
                  <td>
                    <span className={phaseBadgeClass(execution.phase)}>
                      {execution.phase
                        ? PHASE_LABELS[execution.phase] ?? execution.phase
                        : "—"}
                    </span>
                  </td>
                  <td>{formatDuration(execution.duration_ms)}</td>
                  <td>{formatDateTime(execution.created_at)}</td>
                  <td>{execution.model ?? "—"}</td>
                  <td>
                    <div className="compact-table__actions">
                      <button
                        type="button"
                        className="button button--secondary"
                        onClick={() => onOpen(execution.execution_id)}
                      >
                        Ver seguimiento
                      </button>
                      {execution.pull_request ? (
                        <a
                          className="button button--secondary"
                          href={execution.pull_request.url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Ver PR
                        </a>
                      ) : null}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
