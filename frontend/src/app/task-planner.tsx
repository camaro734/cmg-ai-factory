"use client";

import { FormEvent, useState } from "react";

import type { AgentRun, ExecuteResult, ExecutionPlan, Project } from "@/types/api";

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

  function resetExecution() {
    setExecuting(false);
    setExecuteError(null);
    setExecuteResult(null);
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

  const canAutoExecute = plan !== null && plan.risk === "low" && !plan.requires_human_approval;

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
            {canAutoExecute ? (
              <>
                <div className="form-actions">
                  <button
                    type="button"
                    className="button"
                    onClick={handleExecute}
                    disabled={executing}
                  >
                    {executing ? "Ejecutando con Claude..." : "Aprobar y ejecutar con Claude"}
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
                Este plan requiere revisión y aprobación humana. No se puede
                ejecutar automáticamente desde aquí.
              </div>
            )}
          </div>

          {executeError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {executeError}
            </div>
          ) : null}

          {executeResult ? <ExecutionResult result={executeResult} /> : null}
        </article>
      ) : null}
    </section>
  );
}

function ExecutionResult({ result }: { result: ExecuteResult }) {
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
    </div>
  );
}
