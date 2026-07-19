"use client";

import { FormEvent, useState } from "react";

import type { ExecutionPlan, Project } from "@/types/api";

interface TaskPlannerProps {
  projects: Project[];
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
    <section>
      <h2>Nueva tarea</h2>

      <form onSubmit={handleSubmit}>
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

        <label htmlFor="description">Describe el cambio</label>
        <textarea
          id="description"
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={6}
          placeholder="Ejemplo: Añadir una pantalla para consultar las ejecuciones recientes."
          required
        />

        <button type="submit" disabled={loading}>
          {loading ? "Generando plan..." : "Generar plan"}
        </button>
      </form>

      {error ? <p role="alert">{error}</p> : null}

      {plan ? (
        <article>
          <h3>Plan generado</h3>
          <p>
            <strong>Proyecto:</strong> {plan.project}
          </p>
          <p>
            <strong>Agente:</strong> {plan.agent} · {plan.model}
          </p>
          <p>
            <strong>Riesgo:</strong> {plan.risk}
          </p>
          <p>
            <strong>Aprobación humana:</strong>{" "}
            {plan.requires_human_approval ? "Sí" : "No"}
          </p>

          <ol>
            {plan.steps.map((step) => (
              <li key={`${step.order}-${step.kind}`}>{step.description}</li>
            ))}
          </ol>
        </article>
      ) : null}
    </section>
  );
}
