"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { elapsedMs, formatDuration } from "@/lib/format";
import type { Execution, ExecutionListResponse, RunStatus } from "@/types/api";

const POLL_INTERVAL_MS = 5000;

/** Mismo vocabulario cerrado de `RunPhase` que usa el seguimiento detallado,
 * con etiquetas cortas pensadas para una lista compacta. */
const STATUS_LABELS: Record<string, string> = {
  pending: "Pendiente",
  waiting_approval: "Esperando aprobación",
  awaiting_approval: "Esperando tu aprobación",
  preparing_workspace: "Preparando",
  running_agent: "Ejecutando",
  verifying: "Verificando",
  committing: "Creando commit",
  publishing_branch: "Publicando",
  opening_pull_request: "Abriendo Pull Request",
  completed: "Completada",
  failed: "Fallida",
};

// `awaiting_approval` también deja de sondear: solo cambia cuando una persona
// aprueba o rechaza, y al hacerlo la propia acción refresca la vista.
const TERMINAL_PHASES = new Set(["completed", "failed", "awaiting_approval"]);

function statusBadgeClass(phase: string | undefined): string {
  if (phase === "completed") {
    return "badge badge--risk-low";
  }
  if (phase === "failed") {
    return "badge badge--risk-high";
  }
  if (phase === "awaiting_approval") {
    // Ámbar de atención: hay trabajo terminado esperando a una persona.
    return "badge badge--risk-medium";
  }
  return "badge badge--neutral";
}

function rowClassName(phase: string | undefined): string {
  if (phase === "completed") {
    return "executions-table__row executions-table__row--completed";
  }
  if (phase === "failed") {
    return "executions-table__row executions-table__row--failed";
  }
  return "executions-table__row executions-table__row--active";
}

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString("es-ES");
}

interface RecentExecutionsProps {
  onOpen: (executionId: string) => void;
  /** Abre la vista del pipeline (donde viven las aprobaciones). */
  onOpenPipeline: (executionId: string) => void;
}

/** Sección "Ejecuciones recientes": carga las últimas ejecuciones registradas,
 * sondea el estado real de cada una mediante `run-status` y permite reabrir su
 * seguimiento sin recordar el identificador. */
export function RecentExecutions({ onOpen, onOpenPipeline }: RecentExecutionsProps) {
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statuses, setStatuses] = useState<Record<string, RunStatus>>({});
  const [statusErrors, setStatusErrors] = useState<Record<string, string>>({});
  const statusesRef = useRef(statuses);
  statusesRef.current = statuses;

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

  const fetchRunStatus = useCallback(async (executionId: string, cancelledRef: { current: boolean }) => {
    try {
      const response = await fetch(
        `/api/executions/${encodeURIComponent(executionId)}/run-status`,
      );
      const result = (await response.json()) as RunStatus | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result && result.error
            ? result.error
            : "No se ha podido consultar el estado de la ejecución.",
        );
      }

      if (!cancelledRef.current) {
        setStatuses((prev) => ({ ...prev, [executionId]: result as RunStatus }));
        setStatusErrors((prev) => {
          if (!(executionId in prev)) {
            return prev;
          }
          const next = { ...prev };
          delete next[executionId];
          return next;
        });
      }
    } catch (caught) {
      if (!cancelledRef.current) {
        setStatusErrors((prev) => ({
          ...prev,
          [executionId]:
            caught instanceof Error
              ? caught.message
              : "Ha ocurrido un error al consultar el estado.",
        }));
      }
    }
  }, []);

  useEffect(() => {
    if (executions.length === 0) {
      return;
    }

    const cancelledRef = { current: false };
    let timer: ReturnType<typeof setInterval> | null = null;

    async function refresh() {
      const targets = executions.filter((execution) => {
        const status = statusesRef.current[execution.execution_id];
        return !status || !TERMINAL_PHASES.has(status.phase);
      });

      if (targets.length === 0) {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        return;
      }

      await Promise.all(
        targets.map((execution) => fetchRunStatus(execution.execution_id, cancelledRef)),
      );
    }

    refresh();
    timer = setInterval(refresh, POLL_INTERVAL_MS);

    return () => {
      cancelledRef.current = true;
      if (timer) {
        clearInterval(timer);
      }
    };
  }, [executions, fetchRunStatus]);

  return (
    <section className="panel" aria-labelledby="recent-executions-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="recent-executions-heading">Ejecuciones recientes</h2>
          <p className="panel__subtitle">
            Últimos lanzamientos registrados, con su estado en tiempo real.
          </p>
        </div>
        <span className="badge badge--accent">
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
        <div className="executions-table-wrapper">
          <table className="executions-table">
            <thead>
              <tr>
                <th scope="col">Proyecto</th>
                <th scope="col">Estado</th>
                <th scope="col">Rama</th>
                <th scope="col">Fecha</th>
                <th scope="col">Duración</th>
                <th scope="col">
                  <span className="executions-table__actions-header">Acción</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {executions.map((execution) => {
                const status = statuses[execution.execution_id];
                const statusError = statusErrors[execution.execution_id];
                const label = status
                  ? STATUS_LABELS[status.phase] ?? status.phase
                  : statusError
                    ? "Estado no disponible"
                    : "Consultando estado…";

                return (
                  <tr className={rowClassName(status?.phase)} key={execution.execution_id}>
                    <td data-label="Proyecto">
                      <div className="executions-table__cell-stack">
                        <span className="executions-table__project">
                          {execution.project_key}
                        </span>
                        <span
                          className="executions-table__id"
                          title={execution.execution_id}
                        >
                          {execution.execution_id}
                        </span>
                      </div>
                    </td>

                    <td data-label="Estado">
                      <span
                        className={statusBadgeClass(status?.phase)}
                        title={statusError ?? undefined}
                      >
                        {label}
                      </span>
                    </td>

                    <td data-label="Rama">
                      <span className="executions-table__branch" title={execution.branch}>
                        {execution.branch}
                      </span>
                    </td>

                    <td data-label="Fecha">{formatDateTime(execution.created_at)}</td>

                    <td data-label="Duración">
                      {status ? formatDuration(elapsedMs(status)) : "—"}
                    </td>

                    <td data-label="Acción" className="executions-table__actions">
                      {status?.pull_request ? (
                        <a
                          className="button button--secondary button--small"
                          href={status.pull_request.url}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Ver PR
                        </a>
                      ) : null}
                      {status?.phase === "awaiting_approval" ? (
                        <button
                          type="button"
                          className="button button--small"
                          onClick={() => onOpenPipeline(execution.execution_id)}
                        >
                          Revisar y aprobar
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="button button--secondary button--small"
                        onClick={() => onOpen(execution.execution_id)}
                      >
                        Ver seguimiento
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
