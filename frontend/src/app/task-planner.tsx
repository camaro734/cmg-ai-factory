"use client";

import { FormEvent, useEffect, useState } from "react";

import { ExecutionTracker } from "@/app/execution-tracker";
import { PipelineView } from "@/app/pipeline-view";
import { RecentExecutions } from "@/app/recent-executions";
import type { ExecuteResult, ExecutionPlan, Project } from "@/types/api";

/** Respuesta de `/api/execute/pipeline`: la ejecución y su pipeline recién
 * lanzado en segundo plano. */
interface ExecutePipelineResult {
  execution_id: string;
  pipeline: { execution_id: string };
}

interface TaskPlannerProps {
  projects: Project[];
}

const RISK_LABELS: Record<string, string> = {
  low: "Bajo",
  medium: "Medio",
  high: "Alto",
  blocked: "Bloqueado",
};

/** Nombre del parámetro de la URL y clave de `localStorage` donde se conserva
 * la ejecución activa, para poder retomar su seguimiento al recargar. */
const EXECUTION_QUERY_PARAM = "execution";
const EXECUTION_STORAGE_KEY = "cmg-ai-factory:active-execution-id";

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

export function TaskPlanner({ projects }: TaskPlannerProps) {
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const [description, setDescription] = useState("");
  const [plan, setPlan] = useState<ExecutionPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [executing, setExecuting] = useState(false);
  const [executeError, setExecuteError] = useState<string | null>(null);
  const [highRiskConfirmed, setHighRiskConfirmed] = useState(false);
  const [highRiskPhrase, setHighRiskPhrase] = useState("");

  const [activeExecutionId, setActiveExecutionId] = useState<string | null>(null);

  // Vía "empresa": el pipeline completo. Se sigue con su propia vista. Nunca
  // conviven la vía clásica y el pipeline sobre el mismo lanzamiento.
  const [pipelineExecutionId, setPipelineExecutionId] = useState<string | null>(null);
  const [launchingPipeline, setLaunchingPipeline] = useState(false);
  const [pipelineError, setPipelineError] = useState<string | null>(null);

  // Al montar: retoma el seguimiento de la ejecución activa, si la hay, desde
  // la URL (prioridad) o desde `localStorage` (recarga sin el parámetro).
  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get(EXECUTION_QUERY_PARAM);
    const fromStorage = window.localStorage.getItem(EXECUTION_STORAGE_KEY);
    const restored = fromUrl?.trim() || fromStorage?.trim();
    if (restored) {
      setActiveExecutionId(restored);
    }
  }, []);

  // Cada vez que cambia la ejecución activa, se conserva en la URL y en
  // `localStorage`, para que sobreviva a una recarga o a cerrar la pestaña.
  useEffect(() => {
    const url = new URL(window.location.href);
    if (activeExecutionId) {
      url.searchParams.set(EXECUTION_QUERY_PARAM, activeExecutionId);
      window.localStorage.setItem(EXECUTION_STORAGE_KEY, activeExecutionId);
    } else {
      url.searchParams.delete(EXECUTION_QUERY_PARAM);
      window.localStorage.removeItem(EXECUTION_STORAGE_KEY);
    }
    window.history.replaceState(null, "", url.toString());
  }, [activeExecutionId]);

  function resetExecution() {
    setExecuting(false);
    setExecuteError(null);
    setHighRiskConfirmed(false);
    setHighRiskPhrase("");
    setLaunchingPipeline(false);
    setPipelineError(null);
    setPipelineExecutionId(null);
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

      // El agente ya está en marcha en segundo plano: se muestra de inmediato
      // la vista de seguimiento, sin esperar a que termine.
      setPipelineExecutionId(null);
      setActiveExecutionId((result as ExecuteResult).execution.execution_id);
    } catch (caught) {
      setExecuteError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al ejecutar.",
      );
    } finally {
      setExecuting(false);
    }
  }

  async function handleExecutePipeline() {
    if (!plan) {
      return;
    }

    setLaunchingPipeline(true);
    setPipelineError(null);

    try {
      // La descripción original viaja desde aquí (el planificador la conserva
      // en el estado del cliente): no se le vuelve a pedir al usuario.
      const response = await fetch("/api/execute/pipeline", {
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
          confirmation_phrase: plan.risk === "high" ? highRiskPhrase : undefined,
        }),
      });

      const result = (await response.json()) as ExecutePipelineResult | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido lanzar el pipeline.",
        );
      }

      // El pipeline ya corre en segundo plano: se muestra su vista de fases.
      setActiveExecutionId(null);
      setPipelineExecutionId((result as ExecutePipelineResult).execution_id);
    } catch (caught) {
      setPipelineError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al lanzar el pipeline.",
      );
    } finally {
      setLaunchingPipeline(false);
    }
  }

  const canExecute =
    plan !== null &&
    (plan.risk === "low" || plan.risk === "medium" || plan.risk === "high");

  // Riesgo alto: ambas vías (clásica y pipeline) exigen la confirmación
  // reforzada antes de habilitarse.
  const highRiskBlocked =
    plan?.risk === "high" &&
    (!highRiskConfirmed ||
      highRiskPhrase !== "Apruebo la ejecución de esta tarea de alto riesgo");

  return (
    <>
      <section className="panel">
        <div className="panel__header">
          <div className="panel__title-group">
            <h2>Planificador de tareas</h2>
            <p className="panel__subtitle">
              Describe el cambio y la fábrica propondrá un plan antes de ejecutarlo.
            </p>
          </div>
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

                  <div className="plan-result__routes">
                    <button
                      type="button"
                      className="button button--secondary"
                      onClick={handleExecute}
                      disabled={executing || launchingPipeline || highRiskBlocked}
                    >
                      {executing
                        ? "Lanzando el agente..."
                        : plan.requires_human_approval
                          ? "Aprobar (alto riesgo) y ejecutar developer"
                          : "Aprobar y ejecutar con Claude"}
                    </button>

                    <button
                      type="button"
                      className="button button--accent"
                      onClick={handleExecutePipeline}
                      disabled={executing || launchingPipeline || highRiskBlocked}
                      title="Encadena todas las fases de la fábrica hasta la aprobación humana."
                    >
                      {launchingPipeline
                        ? "Lanzando el pipeline..."
                        : "Ejecutar con pipeline completo"}
                    </button>
                  </div>
                  <p className="plan-result__hint">
                    El pipeline completo encadena preflight, developer, seguridad,
                    verificaciones, QA, revisor y entrega, y termina esperando tu aprobación.
                  </p>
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

            {pipelineError ? (
              <div className="alert alert--error alert--spaced" role="alert">
                {pipelineError}
              </div>
            ) : null}
          </article>
        ) : null}
      </section>

      {pipelineExecutionId ? <PipelineView executionId={pipelineExecutionId} /> : null}

      {activeExecutionId ? <ExecutionTracker executionId={activeExecutionId} /> : null}

      <RecentExecutions
        onOpen={(executionId) => {
          setPipelineExecutionId(null);
          setActiveExecutionId(executionId);
        }}
      />
    </>
  );
}
