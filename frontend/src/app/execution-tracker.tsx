"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { formatDuration, formatTime } from "@/lib/format";
import type { Delivery, TrackedRunStatus } from "@/types/api";

const POLL_INTERVAL_MS = 5000;
const TICK_INTERVAL_MS = 1000;

const AGENT_RUN_STATUS_LABELS: Record<string, string> = {
  running: "En curso",
  succeeded: "Completado",
  failed: "Fallido",
  timed_out: "Tiempo agotado",
};

/** Mismas fases terminales que `TERMINAL_PHASES` en el backend: al llegar aquí
 * se deja de sondear. */
const TERMINAL_PHASES = new Set(["completed", "failed"]);

/**
 * Los 7 pasos secuenciales de la línea temporal, en el mismo orden y con el
 * mismo vocabulario cerrado que `RunPhase` en el backend. El desenlace
 * (Completada / Fallida) es un octavo paso que se calcula aparte, porque solo
 * uno de los dos aplica según cómo termine la ejecución.
 */
const TIMELINE_STEPS: { phase: string; label: string }[] = [
  { phase: "waiting_approval", label: "Esperando aprobación" },
  { phase: "preparing_workspace", label: "Preparando workspace" },
  { phase: "running_agent", label: "Ejecutando agente" },
  { phase: "verifying", label: "Verificando" },
  { phase: "committing", label: "Creando commit" },
  { phase: "publishing_branch", label: "Publicando rama" },
  { phase: "opening_pull_request", label: "Abriendo Pull Request" },
];

const LAST_STEP_INDEX = TIMELINE_STEPS.length; // índice del desenlace (7)

/** Traduce una fase del backend al índice de paso que le corresponde en la
 * línea temporal. `pending` es una fase de tránsito muy breve (justo antes de
 * preparar el workspace o de lanzar el agente): se trata como si ya estuviera
 * en el paso siguiente, para no añadir una fila que solo aparecería un
 * instante. */
function stepIndexForPhase(phase: string): number {
  const index = TIMELINE_STEPS.findIndex((step) => step.phase === phase);
  if (index !== -1) {
    return index;
  }
  if (phase === "pending") {
    return 1;
  }
  if (phase === "completed" || phase === "failed") {
    return LAST_STEP_INDEX;
  }
  return 0;
}

type StepState = "done" | "active" | "failed" | "pending";

const STEP_STATE_TEXT: Record<StepState, string> = {
  done: "Completado",
  active: "En curso",
  failed: "Fallida",
  pending: "Pendiente",
};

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

/**
 * Cuando el primer estado que se observa ya está en `failed` (sin haber
 * sondeado antes ninguna fase intermedia), no hay forma de saber en qué paso
 * concreto falló. Se estima a partir del estado del agente, con el mismo
 * razonamiento que usa el backend para decidir el mensaje de error
 * (`run_status_rules.py`): si el agente falló o agotó el plazo, falló
 * "Ejecutando agente"; si el agente terminó bien, falló durante la entrega
 * (se señala el primer paso de entrega); si ni siquiera hubo agente, falló
 * preparando el workspace.
 */
function fallbackFailureIndex(status: TrackedRunStatus): number {
  if (status.agent_run_status === "failed" || status.agent_run_status === "timed_out") {
    return 2; // running_agent
  }
  if (status.agent_run_status === "succeeded") {
    return 3; // verifying: primer paso de la entrega
  }
  return 1; // preparing_workspace: no llegó a lanzarse ningún agente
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

function StepIcon({ state }: { state: StepState }) {
  if (state === "done") {
    return (
      <span className="run-timeline__icon run-timeline__icon--done" aria-hidden="true">
        ✓
      </span>
    );
  }
  if (state === "failed") {
    return (
      <span className="run-timeline__icon run-timeline__icon--failed" aria-hidden="true">
        ✕
      </span>
    );
  }
  if (state === "active") {
    return (
      <span className="run-timeline__icon run-timeline__icon--active" aria-hidden="true" />
    );
  }
  return <span className="run-timeline__icon run-timeline__icon--pending" aria-hidden="true" />;
}

interface TimelineRow {
  key: string;
  label: string;
  state: StepState;
  startedAt: number | null;
  durationLabel: string;
}

interface ExecutionTrackerProps {
  executionId: string;
  /** Notifica cada estado consultado, para que quien lo use (el formulario de
   * la tarea) sepa si la ejecución sigue activa. */
  onStatusChange?: (status: TrackedRunStatus | null) => void;
}

/**
 * Vista de seguimiento de una ejecución en segundo plano, como línea
 * temporal de fases: sondea `GET /api/execute/status` cada cinco segundos y
 * se detiene sola al llegar a una fase terminal (`completed` o `failed`).
 *
 * La entrega es automática en la ruta asíncrona: aquí no hay un botón manual
 * de "Entregar" de partida. Solo aparece "Reintentar entrega" si el agente
 * terminó bien y la entrega automática falló.
 */
export function ExecutionTracker({ executionId, onStatusChange }: ExecutionTrackerProps) {
  const [status, setStatus] = useState<TrackedRunStatus | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState<string | null>(null);
  const [, setTick] = useState(0);

  const onStatusChangeRef = useRef(onStatusChange);
  useEffect(() => {
    onStatusChangeRef.current = onStatusChange;
  }, [onStatusChange]);

  // Hora (del navegador) en la que se observó por primera vez cada paso de la
  // línea temporal. No viene del backend, que solo expone la fase actual: se
  // reconstruye sondeando, así que es una aproximación cuando el sondeo se
  // salta un paso muy corto entre dos consultas.
  const reachedAtRef = useRef<Record<number, number>>({});
  const lastNonTerminalIndexRef = useRef<number | null>(null);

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
      onStatusChangeRef.current?.(tracked);

      const now = Date.now();
      const index = stepIndexForPhase(tracked.phase);
      if (!TERMINAL_PHASES.has(tracked.phase)) {
        lastNonTerminalIndexRef.current = index;
      }
      const reachedIndex =
        tracked.phase === "failed"
          ? lastNonTerminalIndexRef.current ?? fallbackFailureIndex(tracked)
          : index;
      for (let i = 0; i <= reachedIndex; i += 1) {
        if (reachedAtRef.current[i] === undefined) {
          reachedAtRef.current[i] = now;
        }
      }
      // Un éxito implica que todos los pasos intermedios ocurrieron, aunque el
      // sondeo no los haya visto uno a uno.
      if (tracked.phase === "completed") {
        for (let i = 0; i <= LAST_STEP_INDEX; i += 1) {
          if (reachedAtRef.current[i] === undefined) {
            reachedAtRef.current[i] = now;
          }
        }
      }
      if (TERMINAL_PHASES.has(tracked.phase) && reachedAtRef.current[LAST_STEP_INDEX] === undefined) {
        reachedAtRef.current[LAST_STEP_INDEX] = now;
      }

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
    reachedAtRef.current = {};
    lastNonTerminalIndexRef.current = null;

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

  // Mientras la ejecución siga activa, se refresca cada segundo el tiempo
  // transcurrido y la duración del paso en curso, sin esperar al siguiente
  // sondeo de red.
  useEffect(() => {
    if (!status || TERMINAL_PHASES.has(status.phase)) {
      return;
    }
    const timer = setInterval(() => setTick((value) => value + 1), TICK_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [status]);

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
  const isCompleted = status.phase === "completed";
  const isFailed = status.phase === "failed";
  const isTerminal = isCompleted || isFailed;
  const currentIndex = stepIndexForPhase(status.phase);
  const failedAtIndex = Math.min(
    lastNonTerminalIndexRef.current ?? fallbackFailureIndex(status),
    TIMELINE_STEPS.length - 1,
  );
  const progressIndex = isCompleted ? LAST_STEP_INDEX : isFailed ? failedAtIndex : currentIndex;
  const progressPercent = Math.round((progressIndex / LAST_STEP_INDEX) * 100);
  const totalElapsed = elapsedMs(status);

  const rows: TimelineRow[] = TIMELINE_STEPS.map((step, index) => {
    let state: StepState;
    if (isFailed) {
      state = index < failedAtIndex ? "done" : index === failedAtIndex ? "failed" : "pending";
    } else if (isCompleted) {
      state = "done";
    } else {
      state = index < currentIndex ? "done" : index === currentIndex ? "active" : "pending";
    }

    const startedAt = reachedAtRef.current[index] ?? null;
    const nextAt = reachedAtRef.current[index + 1] ?? null;
    let durationLabel = "—";
    if (state === "active" && startedAt !== null) {
      durationLabel = formatDuration(Date.now() - startedAt);
    } else if ((state === "done" || state === "failed") && startedAt !== null && nextAt !== null) {
      durationLabel = nextAt > startedAt ? formatDuration(nextAt - startedAt) : "—";
    }

    return { key: step.phase, label: step.label, state, startedAt, durationLabel };
  });

  const outcomeState: StepState = isCompleted ? "done" : isFailed ? "failed" : "pending";
  rows.push({
    key: "outcome",
    label: isFailed ? "Fallida" : "Completada",
    state: outcomeState,
    startedAt: reachedAtRef.current[LAST_STEP_INDEX] ?? null,
    durationLabel: outcomeState === "pending" ? "—" : formatDuration(totalElapsed),
  });

  // El agente terminó bien pero la fase acabó en fallo: eso solo puede ser la
  // entrega automática, así que aquí sí tiene sentido reintentarla a mano.
  const canRetryDelivery = isFailed && status.agent_run_status === "succeeded";

  return (
    <section className="panel" aria-labelledby="execution-tracker-heading">
      <div className="panel__header">
        <h2 id="execution-tracker-heading">Seguimiento de la ejecución</h2>
        <span
          className={
            isFailed
              ? "badge badge--risk-high"
              : isCompleted
                ? "badge badge--risk-low"
                : "badge badge--neutral"
          }
        >
          {isFailed ? "Fallida" : isCompleted ? "Completada" : "En curso"}
        </span>
      </div>

      <div className="run-progress">
        <div className="run-progress__row">
          <span className="run-progress__percent">{progressPercent}%</span>
          <span className="run-progress__time">
            {isTerminal ? "Tiempo total" : "Tiempo transcurrido"}: {formatDuration(totalElapsed)}
          </span>
        </div>
        <div
          className="run-progress__bar"
          role="progressbar"
          aria-valuenow={progressPercent}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div
            className={`run-progress__fill run-progress__fill--${
              isFailed ? "failed" : isCompleted ? "done" : "active"
            }`}
            style={{ width: `${progressPercent}%` }}
          />
        </div>
      </div>

      <ol className="run-timeline">
        {rows.map((row) => (
          <li key={row.key} className={`run-timeline__step run-timeline__step--${row.state}`}>
            <div className="run-timeline__marker">
              <StepIcon state={row.state} />
            </div>
            <div className="run-timeline__body">
              <div className="run-timeline__top">
                <span className="run-timeline__label">{row.label}</span>
                <span className={`run-timeline__state run-timeline__state--${row.state}`}>
                  {STEP_STATE_TEXT[row.state]}
                </span>
              </div>
              <div className="run-timeline__meta">
                <span>Inicio: {row.startedAt ? formatTime(row.startedAt) : "—"}</span>
                <span>Duración: {row.durationLabel}</span>
              </div>
            </div>
          </li>
        ))}
      </ol>

      <div className="plan-result__meta">
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Resultado del agente</span>
          <span className={agentRunStatusBadgeClass(status.agent_run_status)}>
            {status.agent_run_status
              ? AGENT_RUN_STATUS_LABELS[status.agent_run_status] ?? status.agent_run_status
              : "—"}
          </span>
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
        <div className="run-pr">
          <div className="run-pr__info">
            <span className="run-pr__label">Pull Request #{status.pull_request.number}</span>
            <span className="run-pr__title">{status.pull_request.title}</span>
          </div>
          <a
            className="button button--secondary"
            href={status.pull_request.url}
            target="_blank"
            rel="noreferrer"
          >
            Ver PR
          </a>
        </div>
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
