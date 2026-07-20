"use client";

import { FormEvent, useState } from "react";

import type {
  AgentRun,
  Delivery,
  ExecuteResult,
  ExecutionPlan,
  Project,
} from "@/types/api";

interface TaskPlannerProps {
  projects: Project[];
}

const RISK_LABELS: Record<string, string> = {
  low: "Bajo",
  medium: "Medio",
  high: "Alto",
  blocked: "Bloqueado",
};

const AGENT_STATUS_LABELS: Record<string, string> = {
  running: "En curso",
  succeeded: "Completado",
  failed: "Fallido",
  timed_out: "Tiempo agotado",
};

const DELIVERY_PHASE_LABELS: Record<string, string> = {
  commit: "Commit",
  push: "Subida de la rama",
  pull_request: "Pull Request",
};

const DELIVERY_STATUS_LABELS: Record<string, string> = {
  succeeded: "Completado",
  failed: "Fallido",
  skipped: "Omitido",
};

function deliveryStatusBadgeClass(status: string): string {
  switch (status) {
    case "succeeded":
      return "badge badge--risk-low";
    case "failed":
      return "badge badge--risk-high";
    case "skipped":
      return "badge badge--neutral";
    default:
      return "badge badge--neutral";
  }
}

function riskBadgeClass(risk: string): string {
  switch (risk) {
    case "low":
      return "badge badge--risk-low";
    case "medium":
      return "badge badge--risk-medium";
    case "high":
      return "badge badge--risk-high";
    case "blocked":
      return "badge badge--risk-blocked";
    default:
      return "badge badge--neutral";
  }
}

function agentStatusBadgeClass(status: string): string {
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

function formatDuration(durationMs: number | null): string {
  if (durationMs === null) {
    return "—";
  }
  if (durationMs < 1000) {
    return `${durationMs} ms`;
  }
  const seconds = durationMs / 1000;
  if (seconds < 60) {
    return `${seconds.toFixed(1)} s`;
  }
  const minutes = Math.floor(seconds / 60);
  const restSeconds = Math.round(seconds % 60);
  return `${minutes} min ${restSeconds} s`;
}

export function TaskPlanner({ projects }: TaskPlannerProps) {
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const [description, setDescription] = useState("");
  const [plan, setPlan] = useState<ExecutionPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [executing, setExecuting] = useState(false);
  const [executeError, setExecuteError] = useState<string | null>(null);
  const [executeResult, setExecuteResult] = useState<ExecuteResult | null>(null);
  const [highRiskConfirmed, setHighRiskConfirmed] = useState(false);
  const [highRiskPhrase, setHighRiskPhrase] = useState("");

  const [delivering, setDelivering] = useState(false);
  const [deliverError, setDeliverError] = useState<string | null>(null);
  const [delivery, setDelivery] = useState<Delivery | null>(null);

  function resetExecution() {
    setExecuting(false);
    setExecuteError(null);
    setExecuteResult(null);
    setHighRiskConfirmed(false);
    setHighRiskPhrase("");
    setDelivering(false);
    setDeliverError(null);
    setDelivery(null);
  }

  async function handleDeliver() {
    if (!executeResult) {
      return;
    }

    setDelivering(true);
    setDeliverError(null);
    setDelivery(null);

    try {
      const response = await fetch("/api/deliver", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          execution_id: executeResult.execution.execution_id,
        }),
      });

      const result = (await response.json()) as Delivery | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido entregar la ejecución.",
        );
      }

      setDelivery(result as Delivery);
    } catch (caught) {
      setDeliverError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al entregar.",
      );
    } finally {
      setDelivering(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    setPlan(null);
    resetExecution();

    try {
      const response = await fetch("/api/plan", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          description,
          project_hint: project,
        }),
      });

      const result = (await response.json()) as ExecutionPlan | { error: string };

      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se pudo generar el plan.");
      }

      setPlan(result as ExecutionPlan);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setLoading(false);
    }
  }

  async function handleExecute() {
    if (!plan) {
      return;
    }

    setExecuting(true);
    setExecuteError(null);
    setExecuteResult(null);

    try {
      const response = await fetch("/api/execute", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          work_request_id: plan.work_request_id,
          description,
          project_hint: plan.project,
          plan_fingerprint: plan.plan_fingerprint,
          risk: plan.risk,
          confirmed: plan.risk === "high" ? highRiskConfirmed : undefined,
          confirmation_phrase:
            plan.risk === "high" ? highRiskPhrase : undefined,
        }),
      });

      const result = (await response.json()) as ExecuteResult | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido ejecutar el plan.",
        );
      }

      setExecuteResult(result as ExecuteResult);
    } catch (caught) {
      setExecuteError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al ejecutar.",
      );
    } finally {
      setExecuting(false);
    }
  }

  const canExecute =
    plan !== null &&
    (plan.risk === "low" || plan.risk === "medium" || plan.risk === "high");

  return (
    <section className="panel">
      <div className="panel__header">
        <h2>Nueva tarea</h2>
      </div>

      <form onSubmit={handleSubmit}>
        <div className="form-field">
          <label htmlFor="project">Proyecto</label>
          <select
            id="project"
            value={project}
            onChange={(event) => setProject(event.target.value)}
            required
          >
            {projects.map((item) => (
              <option key={item.key} value={item.key}>
                {item.name}
              </option>
            ))}
          </select>
        </div>

        <div className="form-field">
          <label htmlFor="description">Describe el cambio</label>
          <textarea
            id="description"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            rows={6}
            placeholder="Ejemplo: Añadir una pantalla para consultar las ejecuciones recientes."
            required
          />
        </div>

        <div className="form-actions">
          <button type="submit" className="button" disabled={loading}>
            {loading ? "Generando plan..." : "Generar plan"}
          </button>
        </div>
      </form>

      {error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {error}
        </div>
      ) : null}

      {plan ? (
        <article className="plan-result">
          <h3 className="plan-result__title">Plan generado</h3>

          <div className="plan-result__meta">
            <div className="plan-result__meta-item">
              <span className="plan-result__meta-label">Proyecto</span>
              <span className="plan-result__meta-value">{plan.project}</span>
            </div>

            <div className="plan-result__meta-item">
              <span className="plan-result__meta-label">Agente</span>
              <span className="plan-result__meta-value">
                {plan.agent} · {plan.model}
              </span>
            </div>

            <div className="plan-result__meta-item">
              <span className="plan-result__meta-label">Riesgo</span>
              <span className={riskBadgeClass(plan.risk)}>
                {RISK_LABELS[plan.risk] ?? plan.risk}
              </span>
            </div>

            <div className="plan-result__meta-item">
              <span className="plan-result__meta-label">Aprobación humana</span>
              <span
                className={
                  plan.requires_human_approval
                    ? "badge badge--approval-yes"
                    : "badge badge--approval-no"
                }
              >
                {plan.requires_human_approval ? "Requerida" : "No requerida"}
              </span>
            </div>
          </div>

          <ol className="plan-result__steps">
            {plan.steps.map((step) => (
              <li key={`${step.order}-${step.kind}`}>{step.description}</li>
            ))}
          </ol>

          <div className="plan-result__execute">
            {canExecute ? (
              <>
                {plan.risk === "high" ? (
                  <div className="high-risk-confirmation">
                    <div className="alert alert--warning" role="note">
                      Esta tarea es de riesgo alto. Revisa el plan antes de aprobarla.
                      Nunca se fusionará automáticamente.
                    </div>

                    <label className="high-risk-confirmation__checkbox">
                      <input
                        type="checkbox"
                        checked={highRiskConfirmed}
                        onChange={(event) =>
                          setHighRiskConfirmed(event.target.checked)
                        }
                      />
                      Confirmo que he revisado el plan y autorizo su ejecución.
                    </label>

                    <div className="form-field">
                      <label htmlFor="high-risk-confirmation-phrase">
                        Escribe exactamente:
                        <strong> Apruebo la ejecución de esta tarea de alto riesgo</strong>
                      </label>
                      <input
                        id="high-risk-confirmation-phrase"
                        type="text"
                        value={highRiskPhrase}
                        onChange={(event) => setHighRiskPhrase(event.target.value)}
                        autoComplete="off"
                      />
                    </div>
                  </div>
                ) : null}

                <div className="form-actions">
                  <button
                    type="button"
                    className="button"
                    onClick={handleExecute}
                    disabled={
                      executing ||
                      (plan.risk === "high" &&
                        (!highRiskConfirmed ||
                          highRiskPhrase !== "Apruebo la ejecución de esta tarea de alto riesgo"))
                    }
                  >
                    {executing
                      ? "Ejecutando con Claude..."
                      : plan.requires_human_approval
                        ? "Aprobar tarea de alto riesgo y ejecutar"
                        : "Aprobar y ejecutar con Claude"}
                  </button>
                </div>
                {executing ? (
                  <p className="plan-result__hint">
                    El agente puede tardar varios minutos. No cierres esta pestaña.
                  </p>
                ) : null}
              </>
            ) : (
              <div className="alert" role="note">
                Este plan está bloqueado por la política de seguridad y no
                puede ejecutarse desde la interfaz.
              </div>
            )}
          </div>

          {executeError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {executeError}
            </div>
          ) : null}

          {executeResult ? (
            <ExecutionResult
              result={executeResult}
              onDeliver={handleDeliver}
              delivering={delivering}
              deliverError={deliverError}
              delivery={delivery}
            />
          ) : null}
        </article>
      ) : null}
    </section>
  );
}

/** True si la ejecución terminó bien y dejó cambios: solo entonces hay algo que entregar. */
function canDeliver(run: AgentRun): boolean {
  return (
    run.status === "succeeded" &&
    run.changes !== null &&
    run.changes.files_modified + run.changes.files_created + run.changes.files_deleted > 0
  );
}

function DeliverySection({
  run,
  onDeliver,
  delivering,
  deliverError,
  delivery,
}: {
  run: AgentRun;
  onDeliver: () => void;
  delivering: boolean;
  deliverError: string | null;
  delivery: Delivery | null;
}) {
  if (!canDeliver(run)) {
    return (
      <div className="agent-result__section">
        <h5 className="agent-result__subtitle">Entrega</h5>
        <div className="alert" role="note">
          No hay cambios que entregar: solo se crea un Pull Request cuando el
          agente termina correctamente y deja cambios.
        </div>
      </div>
    );
  }

  return (
    <div className="agent-result__section">
      <h5 className="agent-result__subtitle">Entrega y Pull Request</h5>

      {delivery === null ? (
        <>
          <div className="form-actions">
            <button
              type="button"
              className="button"
              onClick={onDeliver}
              disabled={delivering}
            >
              {delivering ? "Entregando..." : "Entregar (commit, subir y crear Pull Request)"}
            </button>
          </div>
          <p className="plan-result__hint">
            Se hace commit, se sube la rama y se abre un Pull Request contra la
            rama principal. No se fusiona nada: la revisión final es humana.
          </p>
        </>
      ) : (
        <DeliveryResult delivery={delivery} />
      )}

      {deliverError ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {deliverError}
        </div>
      ) : null}
    </div>
  );
}

function DeliveryResult({ delivery }: { delivery: Delivery }) {
  return (
    <div className="agent-result">
      <div className="plan-result__meta">
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Estado</span>
          <span className={deliveryStatusBadgeClass(delivery.status)}>
            {DELIVERY_STATUS_LABELS[delivery.status] ?? delivery.status}
          </span>
        </div>
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Rama</span>
          <span className="plan-result__meta-value">
            {delivery.branch} → {delivery.base_branch}
          </span>
        </div>
      </div>

      <ul className="agent-result__files">
        {delivery.phases.map((phase) => (
          <li key={phase.name}>
            <span className={deliveryStatusBadgeClass(phase.status)}>
              {DELIVERY_STATUS_LABELS[phase.status] ?? phase.status}
            </span>{" "}
            {DELIVERY_PHASE_LABELS[phase.name] ?? phase.name}
            {phase.detail ? ` — ${phase.detail}` : ""}
          </li>
        ))}
      </ul>

      {delivery.pull_request ? (
        <p className="plan-result__hint">
          Pull Request #{delivery.pull_request.number}:{" "}
          <a href={delivery.pull_request.url} target="_blank" rel="noreferrer">
            {delivery.pull_request.title}
          </a>
        </p>
      ) : (
        <div className="alert" role="note">
          No se ha abierto ningún Pull Request. Revisa el estado de las fases.
        </div>
      )}
    </div>
  );
}

function ExecutionResult({
  result,
  onDeliver,
  delivering,
  deliverError,
  delivery,
}: {
  result: ExecuteResult;
  onDeliver: () => void;
  delivering: boolean;
  deliverError: string | null;
  delivery: Delivery | null;
}) {
  const run: AgentRun = result.agent_run;
  const changes = run.changes;

  return (
    <div className="agent-result">
      <h4 className="agent-result__title">Resultado de la ejecución</h4>

      <div className="plan-result__meta">
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Estado</span>
          <span className={agentStatusBadgeClass(run.status)}>
            {AGENT_STATUS_LABELS[run.status] ?? run.status}
          </span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Duración</span>
          <span className="plan-result__meta-value">{formatDuration(run.duration_ms)}</span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Código de salida</span>
          <span className="plan-result__meta-value">
            {run.exit_code === null ? "—" : run.exit_code}
          </span>
        </div>

        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Modelo</span>
          <span className="plan-result__meta-value">{run.model}</span>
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
          <p className="project-card__empty">
            No se ha podido determinar qué cambió el agente.
          </p>
        )}
      </div>

      {run.warnings.length > 0 ? (
        <div className="agent-result__section">
          <h5 className="agent-result__subtitle">Avisos</h5>
          <ul className="agent-result__warnings">
            {run.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {run.stderr.trim().length > 0 ? (
        <div className="agent-result__section">
          <h5 className="agent-result__subtitle">Mensajes de error</h5>
          <pre className="agent-result__output">
            {run.stderr}
            {run.stderr_truncated ? "\n…" : ""}
          </pre>
        </div>
      ) : null}

      <DeliverySection
        run={run}
        onDeliver={onDeliver}
        delivering={delivering}
        deliverError={deliverError}
        delivery={delivery}
      />
    </div>
  );
}
