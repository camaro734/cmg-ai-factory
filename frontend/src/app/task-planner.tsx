"use client";

import { FormEvent, useState } from "react";

import type { ExecutionPlan, Project } from "@/types/api";

interface TaskPlannerProps {
  projects: Project[];
}

const RISK_LABELS: Record<string, string> = {
  low: "Bajo",
  medium: "Medio",
  high: "Alto",
  blocked: "Bloqueado",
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

export function TaskPlanner({ projects }: TaskPlannerProps) {
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const [description, setDescription] = useState("");
  const [plan, setPlan] = useState<ExecutionPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError(null);
    setPlan(null);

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
        </article>
      ) : null}
    </section>
  );
}
