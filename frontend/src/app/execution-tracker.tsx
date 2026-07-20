"use client";

import { useCallback, useEffect, useState } from "react";

import { formatDuration } from "@/lib/format";
import type { Delivery, TrackedRunStatus } from "@/types/api";

const POLL_INTERVAL_MS = 2000;

/** Vocabulario cerrado de `RunPhase`: cada fase tiene un texto fijo en español. */
const PHASE_LABELS: Record<string, string> = {
  pending: "Pendiente",
  waiting_approval: "Esperando aprobación",
  preparing_workspace: "Preparando el espacio de trabajo",
  running_agent: "Ejecutando el agente",
  verifying: "Verificando los cambios",
  committing: "Haciendo commit",
  publishing_branch: "Subiendo la rama",
  opening_pull_request: "Abriendo el Pull Request",
  completed: "Completado",
  failed: "Fallido",
};

const AGENT_RUN_STATUS_LABELS: Record<string, string> = {
  running: "En curso",
  succeeded: "Completado",
  failed: "Fallido",
  timed_out: "Tiempo agotado",
};

/** Mismas fases terminales que `TERMINAL_PHASES` en el backend: al llegar aquí
 * se deja de sondear. */
const TERMINAL_PHASES = new Set(["completed", "failed"]);

function phaseBadgeClass(phase: string): string {
  if (phase === "completed") {
    return "badge badge--risk-low";
  }
  if (phase === "failed") {
    return "badge badge--risk-high";
  }
  return "badge badge--neutral";
}

function agentRunStatusBadgeClass(status: string | null): string {
  switch (status) {
    case "succeeded":
      return "badge badge--risk-low";
    case "running":
      return "badge badge--neutral";
    case "failed":
    case "timed_out":
      return "badge badge--risk-high";
    default:
      return "badge badge--neutral";
  }
}

function elapsedMs(status: TrackedRunStatus): number | null {
  if (status.duration_ms !== null) {
    return status.duration_ms;
  }
  if (!status.started_at) {
    return null;
  }
  const start = new Date(status.started_at).getTime();
  const end = status.finished_at ? new Date(status.finished_at).getTime() : Date.now();
  return Math.max(0, end - start);
}

interface ExecutionTrackerProps {
  executionId: string;
}

/**
 * Vista de seguimiento de una ejecución en segundo plano: sondea
 * `GET /api/execute/status` cada dos segundos y se detiene sola al llegar a
 * una fase terminal (`completed` o `failed`).
 *
 * La entrega es automática en la ruta asíncrona: aquí no hay un botón manual
 * de "Entregar" de partida. Solo aparece "Reintentar entrega" si el agente
 * terminó bien y la entrega automática falló.
 */
export function ExecutionTracker({ executionId }: ExecutionTrackerProps) {
  const [status, setStatus] = useState<TrackedRunStatus | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);

  const fetchStatus = useCallback(async (): Promise<TrackedRunStatus | null> => {
    try {
      const response = await fetch(
        `/api/execute/status?execution_id=${encodeURIComponent(executionId)}`,
      );
      const result = (await response.json()) as TrackedRunStatus | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result && result.error
            ? result.error
            : "No se ha podido consultar el estado de la ejecución.",
        );
      }

      setFetchError(null);
      const tracked = result as TrackedRunStatus;
      setStatus(tracked);
      return tracked;
    } catch (caught) {
      setFetchError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al consultar el estado.",
      );
      return null;
    }
  }, [executionId]);

  useEffect(() => {
    setStatus(null);
    setFetchError(null);
    setRetryError(null);

    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;

    async function poll() {
      if (cancelled) {
        return;
      }
      const result = await fetchStatus();
      if (!cancelled && result && TERMINAL_PHASES.has(result.phase) && timer) {
        clearInterval(timer);
        timer = null;
      }
    }

    poll();
    timer = setInterval(poll, POLL_INTERVAL_MS);

    return () => {
      cancelled = true;
      if (timer) {
        clearInterval(timer);
      }
    };
  }, [executionId, fetchStatus]);

  async function handleRetryDelivery() {
    setRetrying(true);
    setRetryError(null);

    try {
      const response = await fetch("/api/deliver", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ execution_id: executionId }),
      });

      const result = (await response.json()) as Delivery | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido reintentar la entrega.",
        );
      }

      await fetchStatus();
    } catch (caught) {
      setRetryError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al reintentar la entrega.",
      );
    } finally {
      setRetrying(false);
    }
  }

  if (!status) {
    return (
      <section className="panel" aria-labelledby="execution-tracker-heading">
        <div className="panel__header">
          <h2 id="execution-tracker-heading">Seguimiento de la ejecución</h2>
        </div>
        {fetchError ? (
          <div className="alert alert--error" role="alert">
            {fetchError}
          </div>
        ) : (
          <p className="plan-result__hint">Consultando el estado de la ejecución...</p>
        )}
      </section>
    );
  }

  const changes = status.changes;
  // El agente terminó bien pero la fase acabó en fallo: eso solo puede ser la
  // entrega automática, así que aquí sí tiene sentido reintentarla a mano.
  const canRetryDelivery = status.phase === "failed" && status.agent_run_status === "succeeded";

  return (
    <section className="panel" aria-labelledby="execution-tracker-heading">
      <div className="panel__header">
        <h2 id="execution-tracker-heading">Seguimiento de la ejecución</h2>
        <span className={phaseBadgeClass(status.phase)}>
          {PHASE_LABELS[status.phase] ?? status.phase}
        </span>
      </div>

      <div className="plan-result__meta">
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Estado del agente</span>
          <span className={agentRunStatusBadgeClass(status.agent_run_status)}>
            {status.agent_run_status
              ? AGENT_RUN_STATUS_LABELS[status.agent_run_status] ?? status.agent_run_status
              : "—"}
          </span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Tiempo transcurrido</span>
          <span className="plan-result__meta-value">{formatDuration(elapsedMs(status))}</span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Modelo</span>
          <span className="plan-result__meta-value">{status.model ?? "—"}</span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Código de salida</span>
          <span className="plan-result__meta-value">
            {status.exit_code === null ? "—" : status.exit_code}
          </span>
        </div>
      </div>

      <div className="agent-result__section">
        <h5 className="agent-result__subtitle">Archivos modificados</h5>
        {changes ? (
          <>
            <p className="agent-result__counts">
              {changes.files_modified} modificados · {changes.files_created} creados ·{" "}
              {changes.files_deleted} eliminados · +{changes.lines_added} / −
              {changes.lines_removed} líneas
            </p>
            {changes.paths.length > 0 ? (
              <ul className="agent-result__files">
                {changes.paths.map((path) => (
                  <li key={path}>{path}</li>
                ))}
                {changes.paths_truncated ? <li>…</li> : null}
              </ul>
            ) : (
              <p className="project-card__empty">El agente no modificó ningún archivo.</p>
            )}
          </>
        ) : (
          <p className="project-card__empty">Aún no hay información de archivos modificados.</p>
        )}
      </div>

      {status.error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {status.error}
        </div>
      ) : null}

      {status.pull_request ? (
        <p className="plan-result__hint">
          Pull Request #{status.pull_request.number}:{" "}
          <a href={status.pull_request.url} target="_blank" rel="noreferrer">
            {status.pull_request.title}
          </a>
        </p>
      ) : null}

      {canRetryDelivery ? (
        <div className="agent-result__section">
          <div className="form-actions">
            <button
              type="button"
              className="button"
              onClick={handleRetryDelivery}
              disabled={retrying}
            >
              {retrying ? "Reintentando entrega..." : "Reintentar entrega"}
            </button>
          </div>
          {retryError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {retryError}
            </div>
          ) : null}
        </div>
      ) : null}

      {fetchError ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {fetchError}
        </div>
      ) : null}
    </section>
  );
}
