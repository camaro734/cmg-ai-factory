"use client";

import { FormEvent, useEffect, useState } from "react";

import { BlockResolutionPanel } from "@/app/block-resolution";
import { ExecutionTracker } from "@/app/execution-tracker";
import { PipelineView } from "@/app/pipeline-view";
import type {
  ExecuteResult,
  ExecutionPlan,
  Project,
  RefinementAnswer,
  RefineQuestion,
  RefineResult,
} from "@/types/api";

/** Respuesta de `/api/execute/pipeline`: la ejecución y su pipeline recién
 * lanzado en segundo plano. */
interface ExecutePipelineResult {
  execution_id: string;
  pipeline: { execution_id: string };
}

interface TaskPlannerProps {
  projects: Project[];
  /** Solo un administrador puede resolver un plan bloqueado (ADR 0016). */
  isAdmin: boolean;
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

/** Rondas máximas de preguntas de clarificación antes de consolidar y planificar. */
const MAX_REFINE_ROUNDS = 2;

/** Estado del paso de refinamiento previo al plan. El estado de la conversación
 * vive aquí, en el cliente: el backend no persiste nada (ADR 0013). */
type RefineState =
  | { stage: "idle" }
  | { stage: "loading" }
  | {
      stage: "questions";
      questions: RefineQuestion[];
      answeredRounds: number;
      priorAnswers: RefinementAnswer[];
    }
  | { stage: "confirm"; suggested: string; original: string }
  | { stage: "unfeasible"; reason: string };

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

/** Consolida la descripción original con las aclaraciones que dio el usuario,
 * para no perderlas cuando se planifica sin una reformulación del CTO. */
function consolidateDescription(base: string, answers: RefinementAnswer[]): string {
  if (answers.length === 0) {
    return base;
  }
  const clarifications = answers.map((a) => `- ${a.question} → ${a.answer}`).join("\n");
  return `${base}\n\nAclaraciones:\n${clarifications}`;
}

export function TaskPlanner({ projects, isAdmin }: TaskPlannerProps) {
  const [project, setProject] = useState(projects[0]?.key ?? "");
  const [description, setDescription] = useState("");
  // Toggle "Tarea visual" (ADR 0019): al marcarlo, se fuerza la fase de diseño;
  // sin marcar, la heurística del planner decide.
  const [visualTask, setVisualTask] = useState(false);
  // Toggle "Investigar antes" (ADR 0020): fuerza la fase de investigación previa.
  const [researchTask, setResearchTask] = useState(false);
  // Toggle "Publicar automáticamente" (ADR 0022): la aprobación humana, movida
  // al principio. Con él marcado, el pipeline en verde fusiona el PR y (en la
  // fábrica) despliega sin pausas.
  const [autoPublish, setAutoPublish] = useState(false);
  const [plan, setPlan] = useState<ExecutionPlan | null>(null);
  // Nota de lo que quedó pendiente tras un troceo del bloqueo (ADR 0016).
  const [resolutionPendingNote, setResolutionPendingNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const [refine, setRefine] = useState<RefineState>({ stage: "idle" });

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

  // Reintentar como ejecución nueva (ADR 0015): replanifica la misma descripción
  // como una petición nueva y relanza el pipeline, sin retocar nada a mano.
  const [retryingPipeline, setRetryingPipeline] = useState(false);
  const [retryPipelineError, setRetryPipelineError] = useState<string | null>(null);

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
    setRetryingPipeline(false);
    setRetryPipelineError(null);
    setResolutionPendingNote(null);
  }

  /** Genera el plan con la descripción final (consolidada tras el refinamiento,
   * o la original si se planificó directo). Esa descripción es la que viaja
   * después al plan y al pipeline. */
  async function generatePlan(finalDescription: string) {
    setDescription(finalDescription);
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
          description: finalDescription,
          project_hint: project,
          visual: visualTask ? true : null,
          research: researchTask ? true : null,
        }),
      });

      const result = (await response.json()) as ExecutionPlan | { error: string };

      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se pudo generar el plan.");
      }

      setPlan(result as ExecutionPlan);
      setRefine({ stage: "idle" });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
      setRefine({ stage: "idle" });
    } finally {
      setLoading(false);
    }
  }

  /** Llama al CTO para refinar la petición. Nunca bloquea: ante cualquier fallo
   * —o un CTO no configurado ("unavailable")— degrada a planificar directo. */
  async function runRefine(priorAnswers: RefinementAnswer[], answeredRounds: number) {
    setRefine({ stage: "loading" });
    setError(null);
    setPlan(null);
    resetExecution();

    let refinement: RefineResult;
    try {
      const response = await fetch("/api/refine", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          description,
          project_hint: project,
          answers: priorAnswers,
        }),
      });

      if (!response.ok) {
        // El refinamiento no debe bloquear: se planifica con la descripción tal cual.
        await generatePlan(description);
        return;
      }

      refinement = (await response.json()) as RefineResult;
    } catch {
      await generatePlan(description);
      return;
    }

    switch (refinement.outcome) {
      case "unavailable":
        // El CTO no está configurado en esta instancia: se planifica directo.
        await generatePlan(description);
        return;
      case "unfeasible":
        setRefine({
          stage: "unfeasible",
          reason: refinement.reason ?? "La petición no puede convertirse en tarea.",
        });
        return;
      case "clear":
        setRefine({
          stage: "confirm",
          suggested: refinement.refined_description?.trim() || description,
          original: description,
        });
        return;
      case "questions":
        // Agotadas las rondas (o sin preguntas), se consolida y se pasa a confirmar.
        if (answeredRounds >= MAX_REFINE_ROUNDS || refinement.questions.length === 0) {
          setRefine({
            stage: "confirm",
            suggested: consolidateDescription(description, priorAnswers),
            original: description,
          });
          return;
        }
        setRefine({
          stage: "questions",
          questions: refinement.questions,
          answeredRounds,
          priorAnswers,
        });
        return;
    }
  }

  function handleGeneratePlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void runRefine([], 0);
  }

  /** Salta el refinamiento y planifica directo con la descripción actual. */
  function handleSkipRefine() {
    void generatePlan(description);
  }

  /** Envía las respuestas de la ronda actual y pide otra pasada de refinamiento. */
  function handleAnswers(newAnswers: RefinementAnswer[], answeredRounds: number, prior: RefinementAnswer[]) {
    void runRefine([...prior, ...newAnswers], answeredRounds + 1);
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
          // Tarea visual (ADR 0019) e investigación previa (ADR 0020): se reenvía
          // el valor ya decidido en el plan, para que el servidor lo recalcule
          // igual y persista las fases.
          visual: plan.visual,
          research: plan.research,
          auto_publish: autoPublish,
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

  /** Reintenta un pipeline agotado o vetado como una ejecución NUEVA: replanifica
   * la misma descripción (nuevo work_request_id) y relanza el pipeline. Un
   * pipeline terminal no se reanuda (ADR 0014), así que reintentar es siempre una
   * petición nueva; el usuario no reescribe nada. */
  async function handleRetryAsNewExecution() {
    setRetryingPipeline(true);
    setRetryPipelineError(null);

    try {
      const planResponse = await fetch("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          description,
          project_hint: project,
          visual: visualTask ? true : null,
          research: researchTask ? true : null,
        }),
      });
      const planResult = (await planResponse.json()) as ExecutionPlan | { error: string };
      if (!planResponse.ok) {
        throw new Error(
          "error" in planResult ? planResult.error : "No se ha podido replanificar la tarea.",
        );
      }
      const fresh = planResult as ExecutionPlan;
      if (fresh.risk === "blocked") {
        throw new Error(
          "La tarea quedó clasificada como bloqueada al replanificar y no puede ejecutarse.",
        );
      }
      setPlan(fresh);

      const response = await fetch("/api/execute/pipeline", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          work_request_id: fresh.work_request_id,
          description,
          project_hint: fresh.project,
          plan_fingerprint: fresh.plan_fingerprint,
          risk: fresh.risk,
          confirmed: fresh.risk === "high" ? highRiskConfirmed : undefined,
          confirmation_phrase: fresh.risk === "high" ? highRiskPhrase : undefined,
          visual: fresh.visual,
          research: fresh.research,
          auto_publish: autoPublish,
        }),
      });
      const result = (await response.json()) as ExecutePipelineResult | { error: string };
      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido relanzar el pipeline.",
        );
      }
      setPipelineExecutionId((result as ExecutePipelineResult).execution_id);
    } catch (caught) {
      setRetryPipelineError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al reintentar.",
      );
    } finally {
      setRetryingPipeline(false);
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

  const busy = loading || refine.stage === "loading";

  return (
    <>
      <section className="panel">
        <div className="panel__header">
          <div className="panel__title-group">
            <h2>Planificador de tareas</h2>
            <p className="panel__subtitle">
              Describe el cambio y la fábrica lo afinará contigo antes de proponer un plan.
            </p>
          </div>
        </div>

        <form onSubmit={handleGeneratePlan}>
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

          <label className="task-planner__visual-toggle" htmlFor="visual-task">
            <input
              id="visual-task"
              type="checkbox"
              checked={visualTask}
              onChange={(event) => setVisualTask(event.target.checked)}
            />
            <span>
              Tarea visual: genera un mockup aprobable antes de programar. Si no lo marcas, la
              fábrica lo deduce del texto.
            </span>
          </label>

          <label className="task-planner__visual-toggle" htmlFor="research-task">
            <input
              id="research-task"
              type="checkbox"
              checked={researchTask}
              onChange={(event) => setResearchTask(event.target.checked)}
            />
            <span>
              Investigar antes: el Investigador prepara un informe aprobable (con fuentes) antes
              del diseño y del developer. Si no lo marcas, la fábrica lo deduce del texto.
            </span>
          </label>

          <label className="task-planner__visual-toggle" htmlFor="auto-publish">
            <input
              id="auto-publish"
              type="checkbox"
              checked={autoPublish}
              onChange={(event) => setAutoPublish(event.target.checked)}
            />
            <span>
              Publicar automáticamente: si el pipeline termina en verde, aprueba solo cada fase,
              fusiona el Pull Request y despliega, sin esperarte. Marcar esta casilla ES tu
              aprobación, dada por adelantado. El veto de seguridad sigue deteniéndolo todo.
            </span>
          </label>

          <div className="form-actions">
            <button type="submit" className="button" disabled={busy}>
              {refine.stage === "loading"
                ? "Analizando la petición..."
                : loading
                  ? "Generando plan..."
                  : "Generar plan"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              onClick={handleSkipRefine}
              disabled={busy}
              title="Omite el refinamiento del CTO y genera el plan directamente."
            >
              Planificar sin refinar
            </button>
          </div>
        </form>

        {error ? (
          <div className="alert alert--error alert--spaced" role="alert">
            {error}
          </div>
        ) : null}

        {refine.stage === "unfeasible" ? (
          <article className="refine refine--unfeasible">
            <h3 className="refine__title">Esta petición no puede convertirse en tarea</h3>
            <div className="alert alert--warning" role="alert">
              {refine.reason}
            </div>
            <p className="refine__hint">
              Ajusta la descripción arriba y vuelve a intentarlo, o planifica sin refinar
              si crees que es un error.
            </p>
          </article>
        ) : null}

        {refine.stage === "questions" ? (
          <RefineQuestions
            key={refine.answeredRounds}
            questions={refine.questions}
            round={refine.answeredRounds + 1}
            maxRounds={MAX_REFINE_ROUNDS}
            onSubmit={(answers) =>
              handleAnswers(answers, refine.answeredRounds, refine.priorAnswers)
            }
            onSkip={handleSkipRefine}
          />
        ) : null}

        {refine.stage === "confirm" ? (
          <RefineConfirm
            original={refine.original}
            suggested={refine.suggested}
            onConfirm={(chosen) => void generatePlan(chosen)}
          />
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

              {plan.visual ? (
                <div className="plan-result__meta-item">
                  <span className="plan-result__meta-label">Diseño</span>
                  <span className="badge badge--accent">
                    Tarea visual: incluye fase de diseño
                  </span>
                </div>
              ) : null}

              {plan.research ? (
                <div className="plan-result__meta-item">
                  <span className="plan-result__meta-label">Investigación</span>
                  <span className="badge badge--accent">
                    Investigar antes: incluye fase de investigación
                  </span>
                </div>
              ) : null}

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

            {plan.classification_rule ? (
              <p className="plan-result__hint">
                <strong>Regla aplicada:</strong> {plan.classification_rule}
              </p>
            ) : null}

            {resolutionPendingNote ? (
              <div className="alert alert--spaced" role="note">
                <strong>Queda pendiente:</strong> {resolutionPendingNote}
              </div>
            ) : null}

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
                <div className="plan-result__blocked">
                  <div className="alert alert--warning" role="note">
                    Este plan está bloqueado por la política de seguridad.
                    {plan.unblock_condition ? ` ${plan.unblock_condition}` : ""}
                  </div>
                  <BlockResolutionPanel
                    description={description}
                    projectHint={plan.project}
                    isAdmin={isAdmin}
                    onUnblockLaunched={(executionId) => {
                      setActiveExecutionId(null);
                      setResolutionPendingNote(null);
                      setPipelineExecutionId(executionId);
                    }}
                    onReformulated={(newPlan, newDescription, pendingNote) => {
                      setDescription(newDescription);
                      setPlan(newPlan);
                      setResolutionPendingNote(pendingNote);
                    }}
                  />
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

      {pipelineExecutionId ? (
        <PipelineView
          executionId={pipelineExecutionId}
          onRetryAsNew={handleRetryAsNewExecution}
          retryingAsNew={retryingPipeline}
          retryError={retryPipelineError}
          isAdmin={isAdmin}
          designPlanContext={
            plan
              ? {
                  description,
                  planFingerprint: plan.plan_fingerprint,
                  projectHint: plan.project,
                }
              : null
          }
        />
      ) : null}

      {activeExecutionId ? <ExecutionTracker executionId={activeExecutionId} /> : null}
    </>
  );
}

interface RefineQuestionsProps {
  questions: RefineQuestion[];
  round: number;
  maxRounds: number;
  onSubmit: (answers: RefinementAnswer[]) => void;
  onSkip: () => void;
}

/** Formulario de preguntas de clarificación: opciones clicables + texto libre.
 * Su estado se reinicia en cada ronda porque el padre lo monta con `key`. */
function RefineQuestions({ questions, round, maxRounds, onSubmit, onSkip }: RefineQuestionsProps) {
  const [answers, setAnswers] = useState<string[]>(() => questions.map(() => ""));

  function setAnswer(index: number, value: string) {
    setAnswers((current) => current.map((answer, i) => (i === index ? value : answer)));
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const built = questions
      .map((question, index) => ({ question: question.question, answer: answers[index].trim() }))
      .filter((answer) => answer.answer);
    onSubmit(built);
  }

  return (
    <article className="refine refine--questions">
      <h3 className="refine__title">Antes de planificar, aclaremos algunos puntos</h3>
      <p className="refine__hint">
        Ronda {round} de {maxRounds}. Responde lo que puedas; puedes usar las opciones
        sugeridas o escribir tu propia respuesta.
      </p>

      <form onSubmit={submit}>
        {questions.map((question, index) => (
          <div className="refine__question" key={`${index}-${question.question}`}>
            <label htmlFor={`refine-q-${index}`} className="refine__question-text">
              {question.question}
            </label>

            {question.options.length > 0 ? (
              <div className="refine__options">
                {question.options.map((option) => (
                  <button
                    type="button"
                    key={option}
                    className={
                      answers[index] === option
                        ? "chip chip--selected"
                        : "chip"
                    }
                    onClick={() => setAnswer(index, option)}
                  >
                    {option}
                  </button>
                ))}
              </div>
            ) : null}

            <input
              id={`refine-q-${index}`}
              type="text"
              value={answers[index]}
              onChange={(event) => setAnswer(index, event.target.value)}
              placeholder="Tu respuesta"
              autoComplete="off"
            />
          </div>
        ))}

        <div className="form-actions">
          <button type="submit" className="button">
            Enviar respuestas
          </button>
          <button type="button" className="button button--ghost" onClick={onSkip}>
            Planificar sin refinar
          </button>
        </div>
      </form>
    </article>
  );
}

interface RefineConfirmProps {
  original: string;
  suggested: string;
  onConfirm: (chosen: string) => void;
}

/** Confirmación de la descripción final: la reformulación del CTO frente a la
 * original. El usuario elige cuál viaja al plan (y después al pipeline). */
function RefineConfirm({ original, suggested, onConfirm }: RefineConfirmProps) {
  const identical = suggested.trim() === original.trim();
  const [choice, setChoice] = useState<"suggested" | "original">(
    identical ? "original" : "suggested",
  );

  const chosen = choice === "suggested" ? suggested : original;

  return (
    <article className="refine refine--confirm">
      <h3 className="refine__title">Descripción final</h3>
      {identical ? (
        <p className="refine__hint">
          La petición ya está lista para planificar. Esta es la descripción que se usará:
        </p>
      ) : (
        <p className="refine__hint">
          El CTO propone una reformulación más precisa. Elige cuál se usará para el plan
          y el pipeline.
        </p>
      )}

      {identical ? (
        <p className="refine__final">{chosen}</p>
      ) : (
        <div className="refine__choices">
          <label className={choice === "suggested" ? "refine__choice refine__choice--active" : "refine__choice"}>
            <input
              type="radio"
              name="refine-choice"
              checked={choice === "suggested"}
              onChange={() => setChoice("suggested")}
            />
            <span className="refine__choice-tag">Reformulación del CTO</span>
            <span className="refine__choice-text">{suggested}</span>
          </label>
          <label className={choice === "original" ? "refine__choice refine__choice--active" : "refine__choice"}>
            <input
              type="radio"
              name="refine-choice"
              checked={choice === "original"}
              onChange={() => setChoice("original")}
            />
            <span className="refine__choice-tag">Tu descripción original</span>
            <span className="refine__choice-text">{original}</span>
          </label>
        </div>
      )}

      <div className="form-actions">
        <button type="button" className="button" onClick={() => onConfirm(chosen)}>
          Generar plan con esta descripción
        </button>
      </div>
    </article>
  );
}
