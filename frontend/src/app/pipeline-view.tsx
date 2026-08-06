"use client";

import { useCallback, useEffect, useState } from "react";

import { DeployView } from "@/app/deploy-view";
import { formatDuration } from "@/lib/format";
import { renderMarkdown } from "@/lib/markdown";
import type {
  DesignPhase,
  Pipeline,
  ResearchPhase,
  PipelinePhase,
  PipelinePhaseName,
  PipelinePhaseStatus,
  RepairRound,
  SecurityOutcome,
  Verification,
  WorkspaceChanges,
} from "@/types/api";

/** Lo que necesitan los endpoints de aprobación de diseño (ADR 0019): la
 * descripción y la huella del plan que el cliente conserva (el backend no las
 * persiste). Sin esto, la fase de diseño se muestra pero no puede aprobarse desde
 * aquí (p. ej. una ejecución recuperada de "recientes"). */
export interface DesignPlanContext {
  description: string;
  planFingerprint: string;
  projectHint: string | null;
}

const POLL_INTERVAL_MS = 2500;

/** Estados globales de fallo desde los que se puede reintentar como ejecución
 * nueva (ADR 0015): un agotamiento o un veto no se reanudan, se replanifican. */
const FAILURE_STATUSES = new Set(["failed", "security_vetoed"]);

/** Fases del pipeline en su orden canónico, con texto fijo en español. */
const PHASE_LABELS: Record<PipelinePhaseName, string> = {
  prepare_workspace: "Espacio de trabajo",
  preflight: "Preflight",
  developer: "Developer",
  security: "Seguridad",
  verifications: "Verificaciones",
  qa: "QA",
  reviewer: "Revisor",
  delivery: "Entrega",
};

const PHASE_STATUS_LABELS: Record<PipelinePhaseStatus, string> = {
  pending: "Pendiente",
  running: "En curso",
  succeeded: "Completada",
  failed: "Fallida",
  skipped: "Omitida",
  vetoed: "Vetada",
};

const PIPELINE_STATUS_LABELS: Record<string, string> = {
  running: "En curso",
  awaiting_research_approval: "Esperando aprobación de la investigación",
  awaiting_design_approval: "Esperando aprobación del diseño",
  awaiting_approval: "Esperando aprobación",
  security_vetoed: "Vetado por seguridad",
  failed: "Fallido",
};

/** Estados globales terminales: al llegar a uno se deja de sondear (espejo de
 * `TERMINAL_PIPELINE_STATUSES` en el backend). */
const TERMINAL_STATUSES = new Set(["awaiting_approval", "security_vetoed", "failed"]);

function pipelineStatusBadgeClass(status: string): string {
  switch (status) {
    case "awaiting_research_approval":
      return "badge badge--accent";
    case "awaiting_design_approval":
      return "badge badge--accent";
    case "awaiting_approval":
      return "badge badge--accent";
    case "security_vetoed":
      return "badge badge--risk-blocked";
    case "failed":
      return "badge badge--risk-high";
    default:
      return "badge badge--neutral";
  }
}

function phaseStatusBadgeClass(status: PipelinePhaseStatus): string {
  switch (status) {
    case "succeeded":
      return "badge badge--risk-low";
    case "failed":
    case "vetoed":
      return "badge badge--risk-high";
    case "running":
      return "badge badge--accent";
    default:
      return "badge badge--neutral";
  }
}

function verificationBadgeClass(status: string): string {
  return status === "succeeded" ? "badge badge--risk-low" : "badge badge--risk-high";
}

/** Glifo del marcador circular según el estado de la fase. */
function markerGlyph(status: PipelinePhaseStatus, index: number): string {
  switch (status) {
    case "succeeded":
      return "✓";
    case "failed":
      return "!";
    case "vetoed":
      return "⊘";
    case "skipped":
      return "–";
    default:
      return String(index + 1);
  }
}

/** Duración de una fase: cerrada, la diferencia entre marcas; en curso, lo
 * transcurrido hasta ahora. `null` si aún no ha empezado. */
function phaseDurationMs(phase: PipelinePhase): number | null {
  if (!phase.started_at) {
    return null;
  }
  const start = new Date(phase.started_at).getTime();
  const end = phase.finished_at ? new Date(phase.finished_at).getTime() : Date.now();
  return Math.max(0, end - start);
}

/** Cuánto contenido expandible tiene la fase: si es cero, la fila no se abre. */
function phaseHasBody(pipeline: Pipeline, name: PipelinePhaseName): boolean {
  switch (name) {
    case "developer":
      return pipeline.changes !== null || pipeline.developer_agent_run_id !== null;
    case "security":
      return pipeline.security !== null;
    case "verifications":
    case "qa":
      return pipeline.verifications.length > 0;
    case "reviewer":
      return pipeline.report !== null;
    default:
      // La entrega no se expande: su Pull Request se muestra de forma
      // prominente y siempre visible bajo la línea de fases.
      return false;
  }
}

interface PipelineViewProps {
  executionId: string;
  /** Replanifica la misma descripción como una ejecución nueva (ADR 0015). Si
   * no se aporta, no aparece el botón "Reintentar como ejecución nueva". */
  onRetryAsNew?: () => void;
  retryingAsNew?: boolean;
  retryError?: string | null;
  /** Solo un administrador aprueba o rechaza la entrega (ADR 0017). */
  isAdmin?: boolean;
  /** Descripción + huella del plan, para aprobar/iterar/saltar el diseño de una
   * tarea visual (ADR 0019). Ausente cuando la tarea no se lanzó desde aquí. */
  designPlanContext?: DesignPlanContext | null;
}

/**
 * Vista de pipeline por ejecución (ADR 0014): sondea
 * `GET /api/executions/{id}/pipeline` y dibuja la línea de fases con su estado y
 * duración. Cada fase con contenido se expande para ver el detalle: hallazgos
 * de seguridad, resultados de verificaciones, el informe del revisor renderizado
 * y el enlace al Pull Request. Se detiene sola al llegar a un estado terminal.
 *
 * Cuando hay rondas de corrección automática (ADR 0015) las dibuja como una
 * sección aparte ("Corrección N/M"), e indica en qué ronda se resolvió o se
 * agotó. Si el pipeline termina en fallo o veto, ofrece reintentarlo como una
 * ejecución nueva sin obligar a reescribir la tarea.
 */
export function PipelineView({
  executionId,
  onRetryAsNew,
  retryingAsNew = false,
  retryError = null,
  isAdmin = false,
  designPlanContext = null,
}: PipelineViewProps) {
  const [pipeline, setPipeline] = useState<Pipeline | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [deployId, setDeployId] = useState<string | null>(null);
  const [decisionMade, setDecisionMade] = useState(false);

  const fetchPipeline = useCallback(async (): Promise<Pipeline | null> => {
    try {
      const response = await fetch(
        `/api/executions/${encodeURIComponent(executionId)}/pipeline`,
      );
      const result = (await response.json()) as Pipeline | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result && result.error
            ? result.error
            : "No se ha podido consultar el pipeline.",
        );
      }

      setFetchError(null);
      const loaded = result as Pipeline;
      setPipeline(loaded);
      return loaded;
    } catch (caught) {
      setFetchError(
        caught instanceof Error ? caught.message : "Ha ocurrido un error al consultar el pipeline.",
      );
      return null;
    }
  }, [executionId]);

  useEffect(() => {
    setPipeline(null);
    setFetchError(null);
    setDeployId(null);
    setDecisionMade(false);

    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;

    async function poll() {
      if (cancelled) {
        return;
      }
      const result = await fetchPipeline();
      if (!cancelled && result && TERMINAL_STATUSES.has(result.status) && timer) {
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
  }, [executionId, fetchPipeline]);

  if (!pipeline) {
    return (
      <section className="panel" aria-labelledby="pipeline-heading">
        <div className="panel__header">
          <div className="panel__title-group">
            <h2 id="pipeline-heading">Pipeline del ciclo de vida</h2>
          </div>
        </div>
        {fetchError ? (
          <div className="alert alert--error" role="alert">
            {fetchError}
          </div>
        ) : (
          <p className="plan-result__hint">Consultando el pipeline…</p>
        )}
      </section>
    );
  }

  const totalDuration = phaseDurationMs({
    name: "prepare_workspace",
    status: "running",
    detail: null,
    started_at: pipeline.started_at,
    finished_at: pipeline.finished_at,
  });

  return (
    <>
    <section className="panel" aria-labelledby="pipeline-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="pipeline-heading">Pipeline del ciclo de vida</h2>
          <p className="panel__subtitle">
            Todas las fases de la fábrica, de principio a aprobación humana.
          </p>
        </div>
        <span className={pipelineStatusBadgeClass(pipeline.status)}>
          {PIPELINE_STATUS_LABELS[pipeline.status] ?? pipeline.status}
        </span>
      </div>

      <div className="pipeline__summary">
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Proyecto</span>
          <span className="plan-result__meta-value">{pipeline.project_key}</span>
        </div>
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Rama</span>
          <span className="plan-result__meta-value">{pipeline.branch}</span>
        </div>
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Duración total</span>
          <span className="plan-result__meta-value">{formatDuration(totalDuration)}</span>
        </div>
        <div className="plan-result__meta-item">
          <span className="plan-result__meta-label">Lanzado por</span>
          <span className="plan-result__meta-value">{pipeline.requested_by}</span>
        </div>
        {pipeline.budget_usd > 0 ? (
          <div className="plan-result__meta-item">
            <span className="plan-result__meta-label">Coste acumulado</span>
            <span className="plan-result__meta-value">
              ${pipeline.budget_usd.toFixed(2)}
            </span>
          </div>
        ) : null}
      </div>

      {pipeline.failure_reason ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {pipeline.failure_reason}
        </div>
      ) : null}

      {pipeline.research ? (
        <ResearchSection
          research={pipeline.research}
          executionId={executionId}
          isAdmin={isAdmin}
          awaiting={pipeline.status === "awaiting_research_approval"}
          planContext={designPlanContext}
          onUpdated={setPipeline}
        />
      ) : null}

      {pipeline.design ? (
        <DesignSection
          design={pipeline.design}
          executionId={executionId}
          isAdmin={isAdmin}
          awaiting={pipeline.status === "awaiting_design_approval"}
          planContext={designPlanContext}
          onUpdated={setPipeline}
        />
      ) : null}

      <div className="pipeline__timeline">
        {pipeline.phases.map((phase, index) => (
          <PhaseRow key={phase.name} pipeline={pipeline} phase={phase} index={index} />
        ))}
      </div>

      {pipeline.repairs.length > 0 ? (
        <RepairRoundsSection pipeline={pipeline} />
      ) : null}

      <ResolutionBanner pipeline={pipeline} />

      {onRetryAsNew && FAILURE_STATUSES.has(pipeline.status) ? (
        <div className="agent-result__section">
          <div className="form-actions">
            <button
              type="button"
              className="button"
              onClick={onRetryAsNew}
              disabled={retryingAsNew}
            >
              {retryingAsNew
                ? "Replanificando…"
                : "Reintentar como ejecución nueva"}
            </button>
          </div>
          <p className="plan-result__hint">
            Vuelve a planificar la misma descripción como una petición nueva y relanza el
            pipeline. Una ejecución agotada o vetada no se reanuda: reintentar es siempre
            una ejecución nueva.
          </p>
          {retryError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {retryError}
            </div>
          ) : null}
        </div>
      ) : null}

      {pipeline.pull_request ? (
        <p className="plan-result__hint plan-result__execute">
          Pull Request #{pipeline.pull_request.number}:{" "}
          <a href={pipeline.pull_request.url} target="_blank" rel="noreferrer">
            {pipeline.pull_request.title}
          </a>
        </p>
      ) : null}

      {pipeline.status === "awaiting_approval" && pipeline.pull_request && !decisionMade ? (
        <ApprovalPanel
          executionId={executionId}
          report={pipeline.report}
          isAdmin={isAdmin}
          onDecided={(startedDeployId) => {
            setDecisionMade(true);
            if (startedDeployId) {
              setDeployId(startedDeployId);
            }
          }}
        />
      ) : null}

      {pipeline.warnings.length > 0 ? (
        <div className="agent-result__section">
          <h5 className="agent-result__subtitle">Avisos</h5>
          <ul className="agent-result__warnings">
            {pipeline.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
    {deployId ? <DeployView deployId={deployId} /> : null}
    </>
  );
}

const RESEARCH_STATUS_LABELS: Record<string, string> = {
  running: "Investigando…",
  awaiting_approval: "Esperando tu aprobación",
  approved: "Investigación aprobada",
  skipped: "Investigación saltada",
  vetoed: "Informe vetado por seguridad",
  failed: "El investigador falló",
};

/**
 * Fase de investigación previa (ADR 0020). Muestra el informe de la ronda actual:
 * hallazgos con sus fuentes enlazadas, recomendaciones, riesgos y referencias
 * descartadas. Todo el contenido llega ya saneado y auditado por Seguridad; las
 * fuentes se abren en pestaña nueva sin referer. Cuando el pipeline espera
 * aprobación, ofrece aprobar, pedir más (texto libre → el investigador amplía,
 * máximo de rondas en el servidor) o saltar la investigación.
 */
function ResearchSection({
  research,
  executionId,
  isAdmin,
  awaiting,
  planContext,
  onUpdated,
}: {
  research: ResearchPhase;
  executionId: string;
  isAdmin: boolean;
  awaiting: boolean;
  planContext: DesignPlanContext | null;
  onUpdated: (pipeline: Pipeline) => void;
}) {
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState<null | "approve" | "changes" | "skip">(null);
  const [error, setError] = useState<string | null>(null);

  const current =
    research.rounds.length > 0 ? research.rounds[research.rounds.length - 1] : null;

  const act = useCallback(
    async (action: "approve" | "changes" | "skip") => {
      if (!planContext) {
        return;
      }
      if (action === "changes" && !feedback.trim()) {
        setError("Describe qué quieres ampliar o aclarar del informe.");
        return;
      }
      setBusy(action);
      setError(null);
      try {
        const body: Record<string, unknown> = {
          description: planContext.description,
          project_hint: planContext.projectHint,
          plan_fingerprint: planContext.planFingerprint,
        };
        if (action === "changes") {
          body.feedback = feedback.trim();
        }
        const response = await fetch(
          `/api/executions/${encodeURIComponent(executionId)}/pipeline/research/${action}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
        );
        const result = (await response.json()) as Pipeline | { error: string };
        if (!response.ok) {
          throw new Error(
            "error" in result && result.error
              ? result.error
              : "No se ha podido continuar con la investigación.",
          );
        }
        setFeedback("");
        onUpdated(result as Pipeline);
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
      } finally {
        setBusy(null);
      }
    },
    [planContext, feedback, executionId, onUpdated],
  );

  const report = current?.report ?? null;

  return (
    <section className="design-panel research-panel" aria-labelledby="research-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h3 id="research-heading">Investigación</h3>
          <p className="panel__subtitle">
            {research.status === "approved" && research.approved_round !== null
              ? `Aprobada en la ronda ${research.approved_round} de ${research.rounds.length}.`
              : `Informe de investigación previa (ronda ${research.rounds.length}).`}
          </p>
        </div>
        <span className="badge badge--accent">
          {RESEARCH_STATUS_LABELS[research.status] ?? research.status}
        </span>
      </div>

      {report ? (
        <div className="research-report">
          {report.findings.length > 0 ? (
            <div className="agent-result__section">
              <h5 className="agent-result__subtitle">Hallazgos</h5>
              <ul className="research-report__findings">
                {report.findings.map((finding, index) => (
                  <li key={index}>
                    <p>{finding.claim}</p>
                    <p className="plan-result__hint">
                      Relevancia: {finding.relevance}
                      {" — Fuente: "}
                      {finding.source_url ? (
                        <a href={finding.source_url} target="_blank" rel="noreferrer noopener">
                          {finding.source_url}
                        </a>
                      ) : (
                        "conocimiento del modelo / documentación interna"
                      )}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {report.recommendations.length > 0 ? (
            <div className="agent-result__section">
              <h5 className="agent-result__subtitle">Recomendaciones</h5>
              <ul>
                {report.recommendations.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {report.risks.length > 0 ? (
            <div className="agent-result__section">
              <h5 className="agent-result__subtitle">Riesgos a evitar</h5>
              <ul>
                {report.risks.map((item, index) => (
                  <li key={index}>{item}</li>
                ))}
              </ul>
            </div>
          ) : null}

          {report.discarded.length > 0 ? (
            <div className="agent-result__section">
              <h5 className="agent-result__subtitle">Referencias descartadas</h5>
              <ul>
                {report.discarded.map((item, index) => (
                  <li key={index}>
                    {item.reference} — {item.reason}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          <p className="plan-result__hint">
            {report.used_web_search
              ? `Búsquedas web ejecutadas: ${report.queries_used}.`
              : "Sin búsqueda web: informe basado solo en conocimiento del modelo."}
            {report.limitations ? ` Limitaciones: ${report.limitations}` : null}
          </p>
          {current?.feedback ? (
            <p className="design-panel__notes design-panel__notes--feedback">
              Ampliación pedida en esta ronda: {current.feedback}
            </p>
          ) : null}
        </div>
      ) : (
        <p className="plan-result__hint">Generando el informe…</p>
      )}

      {awaiting && !isAdmin ? (
        <p className="alert alert--warning" role="note">
          El informe está listo. Un administrador debe aprobarlo, pedir más o saltarlo.
        </p>
      ) : null}

      {awaiting && isAdmin && !planContext ? (
        <p className="alert alert--warning" role="note">
          Para aprobar, pedir más o saltar la investigación, hazlo desde el planificador donde
          lanzaste la tarea (la descripción vive en el cliente, no se persiste).
        </p>
      ) : null}

      {awaiting && isAdmin && planContext ? (
        <div className="design-panel__actions">
          <div className="form-actions">
            <button
              type="button"
              className="button button--accent"
              onClick={() => act("approve")}
              disabled={busy !== null}
            >
              {busy === "approve" ? "Aprobando…" : "Aprobar investigación"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => act("skip")}
              disabled={busy !== null}
            >
              {busy === "skip" ? "Saltando…" : "Saltar"}
            </button>
          </div>
          <label className="form-field" htmlFor="research-feedback">
            <span>Pedir más</span>
            <textarea
              id="research-feedback"
              value={feedback}
              onChange={(event) => setFeedback(event.target.value)}
              rows={3}
              placeholder="Describe qué ampliar o aclarar y el investigador lo añadirá…"
              disabled={busy !== null}
            />
          </label>
          <div className="form-actions">
            <button
              type="button"
              className="button button--secondary"
              onClick={() => act("changes")}
              disabled={busy !== null || !feedback.trim()}
            >
              {busy === "changes" ? "Enviando…" : "Pedir más"}
            </button>
          </div>
        </div>
      ) : null}

      {error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {error}
        </div>
      ) : null}
    </section>
  );
}

const DESIGN_STATUS_LABELS: Record<string, string> = {
  running: "Generando el mockup…",
  awaiting_approval: "Esperando tu aprobación",
  approved: "Diseño aprobado",
  skipped: "Diseño saltado",
  failed: "El diseñador falló",
};

/**
 * Fase de diseño de una tarea visual (ADR 0019). Muestra el mockup de la ronda
 * actual en un `<iframe sandbox>` estricto —sin scripts, sin formularios activos,
 * sin navegación—: aunque el HTML ya se validó en el backend, el aislamiento del
 * iframe es la barrera real. Cuando el pipeline espera aprobación, ofrece aprobar,
 * pedir cambios (texto libre → el diseñador itera) o saltar el diseño.
 */
function DesignSection({
  design,
  executionId,
  isAdmin,
  awaiting,
  planContext,
  onUpdated,
}: {
  design: DesignPhase;
  executionId: string;
  isAdmin: boolean;
  awaiting: boolean;
  planContext: DesignPlanContext | null;
  onUpdated: (pipeline: Pipeline) => void;
}) {
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState<null | "approve" | "changes" | "skip">(null);
  const [error, setError] = useState<string | null>(null);

  const current = design.rounds.length > 0 ? design.rounds[design.rounds.length - 1] : null;

  const act = useCallback(
    async (action: "approve" | "changes" | "skip") => {
      if (!planContext) {
        return;
      }
      if (action === "changes" && !feedback.trim()) {
        setError("Describe los cambios que quieres en el diseño.");
        return;
      }
      setBusy(action);
      setError(null);
      try {
        const body: Record<string, unknown> = {
          description: planContext.description,
          project_hint: planContext.projectHint,
          plan_fingerprint: planContext.planFingerprint,
        };
        if (action === "changes") {
          body.feedback = feedback.trim();
        }
        const response = await fetch(
          `/api/executions/${encodeURIComponent(executionId)}/pipeline/design/${action}`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          },
        );
        const result = (await response.json()) as Pipeline | { error: string };
        if (!response.ok) {
          throw new Error(
            "error" in result && result.error
              ? result.error
              : "No se ha podido continuar con el diseño.",
          );
        }
        setFeedback("");
        onUpdated(result as Pipeline);
      } catch (caught) {
        setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
      } finally {
        setBusy(null);
      }
    },
    [planContext, feedback, executionId, onUpdated],
  );

  return (
    <section className="design-panel" aria-labelledby="design-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h3 id="design-heading">Diseño</h3>
          <p className="panel__subtitle">
            {design.status === "approved" && design.approved_round !== null
              ? `Aprobado en la ronda ${design.approved_round} de ${design.rounds.length}.`
              : `Mockup de la interfaz antes de implementar (ronda ${design.rounds.length}).`}
          </p>
        </div>
        <span className="badge badge--accent">
          {DESIGN_STATUS_LABELS[design.status] ?? design.status}
        </span>
      </div>

      {current ? (
        <>
          <iframe
            className="design-mockup"
            title="Mockup del diseño"
            sandbox=""
            srcDoc={current.mockup_html}
          />
          {current.notes ? <p className="design-panel__notes">{current.notes}</p> : null}
          {current.feedback ? (
            <p className="design-panel__notes design-panel__notes--feedback">
              Cambios pedidos en esta ronda: {current.feedback}
            </p>
          ) : null}
        </>
      ) : (
        <p className="plan-result__hint">Generando el mockup…</p>
      )}

      {awaiting && !isAdmin ? (
        <p className="alert alert--warning" role="note">
          El diseño está listo. Un administrador debe aprobarlo, pedir cambios o saltarlo.
        </p>
      ) : null}

      {awaiting && isAdmin && !planContext ? (
        <p className="alert alert--warning" role="note">
          Para aprobar, pedir cambios o saltar el diseño, hazlo desde el planificador donde
          lanzaste la tarea (la descripción vive en el cliente, no se persiste).
        </p>
      ) : null}

      {awaiting && isAdmin && planContext ? (
        <div className="design-panel__actions">
          <div className="form-actions">
            <button
              type="button"
              className="button button--accent"
              onClick={() => act("approve")}
              disabled={busy !== null}
            >
              {busy === "approve" ? "Aprobando…" : "Aprobar diseño"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => act("skip")}
              disabled={busy !== null}
            >
              {busy === "skip" ? "Saltando…" : "Saltar diseño"}
            </button>
          </div>
          <label className="form-field" htmlFor="design-feedback">
            <span>Pedir cambios</span>
            <textarea
              id="design-feedback"
              value={feedback}
              onChange={(event) => setFeedback(event.target.value)}
              rows={3}
              placeholder="Describe qué cambiar del mockup y el diseñador lo iterará…"
              disabled={busy !== null}
            />
          </label>
          <div className="form-actions">
            <button
              type="button"
              className="button button--secondary"
              onClick={() => act("changes")}
              disabled={busy !== null || !feedback.trim()}
            >
              {busy === "changes" ? "Enviando…" : "Pedir cambios"}
            </button>
          </div>
        </div>
      ) : null}

      {error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {error}
        </div>
      ) : null}
    </section>
  );
}

/** Panel de aprobación de un clic (ADR 0017): el informe del revisor en primer
 * plano (prosa, no diff) y dos botones. Solo un administrador aprueba o rechaza. */
function ApprovalPanel({
  executionId,
  report,
  isAdmin,
  onDecided,
}: {
  executionId: string;
  report: Pipeline["report"];
  isAdmin: boolean;
  onDecided: (deployId: string | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");

  async function approve() {
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(
        `/api/executions/${encodeURIComponent(executionId)}/approve-delivery`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" },
      );
      const result = (await response.json()) as
        | { outcome: string; deploy_id: string | null }
        | { error: string };
      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se ha podido aprobar.");
      }
      onDecided((result as { deploy_id: string | null }).deploy_id);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Error al aprobar.");
      setBusy(false);
    }
  }

  async function reject() {
    if (!reason.trim()) {
      setError("Escribe un motivo para rechazar.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(
        `/api/executions/${encodeURIComponent(executionId)}/reject-delivery`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason: reason.trim() }),
        },
      );
      const result = (await response.json()) as { error?: string };
      if (!response.ok) {
        throw new Error(result.error ?? "No se ha podido rechazar.");
      }
      onDecided(null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Error al rechazar.");
      setBusy(false);
    }
  }

  return (
    <div className="approval-panel">
      <h5 className="agent-result__subtitle">Informe del revisor</h5>
      {report ? (
        <div className="pipeline-report">{renderMarkdown(report.markdown)}</div>
      ) : (
        <p className="project-card__empty">El revisor no dejó informe.</p>
      )}

      {!isAdmin ? (
        <div className="alert" role="note">
          Un administrador debe revisar el informe y decidir si se publica.
        </div>
      ) : rejecting ? (
        <div className="agent-result__section">
          <div className="form-field">
            <label htmlFor="reject-reason">Motivo del rechazo</label>
            <textarea
              id="reject-reason"
              rows={3}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="Por qué no se publica este cambio."
            />
          </div>
          <div className="form-actions">
            <button type="button" className="button" onClick={reject} disabled={busy}>
              {busy ? "Rechazando…" : "Confirmar rechazo"}
            </button>
            <button
              type="button"
              className="button button--ghost"
              onClick={() => setRejecting(false)}
              disabled={busy}
            >
              Cancelar
            </button>
          </div>
        </div>
      ) : (
        <div className="form-actions">
          <button type="button" className="button button--accent" onClick={approve} disabled={busy}>
            {busy ? "Publicando…" : "Aprobar y publicar"}
          </button>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => setRejecting(true)}
            disabled={busy}
          >
            Rechazar con motivo
          </button>
        </div>
      )}

      {error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {error}
        </div>
      ) : null}
    </div>
  );
}

/** Indica en qué ronda se resolvió el pipeline o si se agotaron las correcciones. */
function ResolutionBanner({ pipeline }: { pipeline: Pipeline }) {
  const total = pipeline.repairs.length;
  if (total === 0) {
    return null;
  }
  if (pipeline.resolved_attempt !== null && pipeline.resolved_attempt > 0) {
    return (
      <p className="plan-result__hint plan-result__execute">
        Resuelto en la corrección {pipeline.resolved_attempt}/{total}.
      </p>
    );
  }
  if (FAILURE_STATUSES.has(pipeline.status)) {
    return (
      <p className="plan-result__hint">
        {pipeline.status === "security_vetoed"
          ? `Vetado por seguridad durante la corrección ${total}/${total}.`
          : `Agotadas las ${total} rondas de corrección sin lograr el verde.`}
      </p>
    );
  }
  return null;
}

/** Sección con las rondas de corrección automática, cada una con sus fases y su
 * salida tipada (ADR 0015). */
function RepairRoundsSection({ pipeline }: { pipeline: Pipeline }) {
  const total = pipeline.repairs.length;
  return (
    <div className="agent-result__section">
      <h5 className="agent-result__subtitle">Rondas de corrección ({total})</h5>
      {pipeline.repairs.map((round) => (
        <RepairRoundBlock key={round.attempt} round={round} total={total} />
      ))}
    </div>
  );
}

function RepairRoundBlock({ round, total }: { round: RepairRound; total: number }) {
  const qa = round.phases.find((p) => p.name === "qa");
  const passed = qa?.status === "succeeded";
  const defaultOpen = !passed;
  return (
    <details className="pipeline-repair" open={defaultOpen}>
      <summary className="pipeline-repair__summary">
        <span className="pipeline-repair__title">
          Corrección {round.attempt}/{total}
        </span>
        <span className={passed ? "badge badge--risk-low" : "badge badge--risk-high"}>
          {passed ? "Verde" : "Sin pasar"}
        </span>
      </summary>
      <div className="pipeline__timeline">
        {round.phases.map((phase, index) => (
          <RepairPhaseRow key={phase.name} round={round} phase={phase} index={index} />
        ))}
      </div>
    </details>
  );
}

function RepairPhaseRow({
  round,
  phase,
  index,
}: {
  round: RepairRound;
  phase: PipelinePhase;
  index: number;
}) {
  const duration = phaseDurationMs(phase);
  const hasBody = repairPhaseHasBody(round, phase.name);

  const summary = (
    <>
      <span
        className={`pipeline-phase__marker pipeline-phase__marker--${phase.status}`}
        aria-hidden="true"
      >
        {markerGlyph(phase.status, index)}
      </span>
      <span className="pipeline-phase__info">
        <span className="pipeline-phase__name">{PHASE_LABELS[phase.name]}</span>
        {phase.detail ? <span className="pipeline-phase__detail">{phase.detail}</span> : null}
      </span>
      <span className="pipeline-phase__meta">
        {duration !== null ? (
          <span className="pipeline-phase__duration">{formatDuration(duration)}</span>
        ) : null}
        <span className={phaseStatusBadgeClass(phase.status)}>
          {PHASE_STATUS_LABELS[phase.status]}
        </span>
      </span>
    </>
  );

  if (!hasBody) {
    return (
      <div className="pipeline-phase pipeline-phase--static">
        <div className="pipeline-phase__summary">{summary}</div>
      </div>
    );
  }

  const defaultOpen =
    phase.status === "running" || phase.status === "failed" || phase.status === "vetoed";

  return (
    <details className="pipeline-phase" open={defaultOpen}>
      <summary className="pipeline-phase__summary">{summary}</summary>
      <div className="pipeline-phase__body">
        <RepairPhaseBody round={round} phase={phase} />
      </div>
    </details>
  );
}

/** Cuánto contenido expandible tiene una fase de corrección. */
function repairPhaseHasBody(round: RepairRound, name: PipelinePhaseName): boolean {
  switch (name) {
    case "developer":
      return round.changes !== null || round.developer_agent_run_id !== null;
    case "security":
      return round.security !== null;
    case "verifications":
    case "qa":
      return round.verifications.length > 0;
    default:
      return false;
  }
}

function RepairPhaseBody({ round, phase }: { round: RepairRound; phase: PipelinePhase }) {
  switch (phase.name) {
    case "developer":
      return <DeveloperBody changes={round.changes} />;
    case "security":
      return <SecurityBody security={round.security} />;
    case "verifications":
      return <VerificationsBody verifications={round.verifications} />;
    case "qa":
      return <QaBody verifications={round.verifications} />;
    default:
      return null;
  }
}

function PhaseRow({
  pipeline,
  phase,
  index,
}: {
  pipeline: Pipeline;
  phase: PipelinePhase;
  index: number;
}) {
  const duration = phaseDurationMs(phase);
  const hasBody = phaseHasBody(pipeline, phase.name);

  const summary = (
    <>
      <span
        className={`pipeline-phase__marker pipeline-phase__marker--${phase.status}`}
        aria-hidden="true"
      >
        {markerGlyph(phase.status, index)}
      </span>
      <span className="pipeline-phase__info">
        <span className="pipeline-phase__name">{PHASE_LABELS[phase.name]}</span>
        {phase.detail ? <span className="pipeline-phase__detail">{phase.detail}</span> : null}
      </span>
      <span className="pipeline-phase__meta">
        {duration !== null ? (
          <span className="pipeline-phase__duration">{formatDuration(duration)}</span>
        ) : null}
        <span className={phaseStatusBadgeClass(phase.status)}>
          {PHASE_STATUS_LABELS[phase.status]}
        </span>
      </span>
    </>
  );

  if (!hasBody) {
    return (
      <div className="pipeline-phase pipeline-phase--static">
        <div className="pipeline-phase__summary">{summary}</div>
      </div>
    );
  }

  // Se abre por defecto la fase que llama la atención: en curso o detenida.
  const defaultOpen =
    phase.status === "running" || phase.status === "failed" || phase.status === "vetoed";

  return (
    <details className="pipeline-phase" open={defaultOpen}>
      <summary className="pipeline-phase__summary">{summary}</summary>
      <div className="pipeline-phase__body">
        <PhaseBody pipeline={pipeline} phase={phase} />
      </div>
    </details>
  );
}

function PhaseBody({ pipeline, phase }: { pipeline: Pipeline; phase: PipelinePhase }) {
  switch (phase.name) {
    case "developer":
      return <DeveloperBody changes={pipeline.changes} />;
    case "security":
      return <SecurityBody security={pipeline.security} />;
    case "verifications":
      return <VerificationsBody verifications={pipeline.verifications} />;
    case "qa":
      return <QaBody verifications={pipeline.verifications} />;
    case "reviewer":
      return <ReviewerBody pipeline={pipeline} />;
    default:
      return null;
  }
}

function DeveloperBody({ changes }: { changes: WorkspaceChanges | null }) {
  return (
    <>
      {changes ? (
        <div>
          <h5 className="agent-result__subtitle">Cambios en el árbol de trabajo</h5>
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
          ) : null}
        </div>
      ) : (
        <p className="project-card__empty">Sin recuento de cambios.</p>
      )}
    </>
  );
}

function SecurityBody({ security }: { security: SecurityOutcome | null }) {
  if (!security) {
    return <p className="project-card__empty">Sin veredicto de seguridad.</p>;
  }
  const vetoed = security.decision === "veto";
  return (
    <>
      <div>
        <h5 className="agent-result__subtitle">Veredicto</h5>
        <span className={vetoed ? "badge badge--risk-high" : "badge badge--risk-low"}>
          {vetoed ? "Veto (vinculante)" : "Visto bueno"}
        </span>
      </div>
      {security.findings.length > 0 ? (
        <div>
          <h5 className="agent-result__subtitle">
            Hallazgos ({security.findings.length})
          </h5>
          <ul className="pipeline-findings">
            {security.findings.map((finding, index) => (
              <li className="pipeline-finding" key={index}>
                <span className="badge badge--risk-high">{finding.kind}</span>
                <span>{finding.detail}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="project-card__empty">Sin hallazgos.</p>
      )}
    </>
  );
}

function VerificationsBody({ verifications }: { verifications: Verification[] }) {
  if (verifications.length === 0) {
    return <p className="project-card__empty">No se declararon verificaciones.</p>;
  }
  return (
    <ul className="pipeline-verifications">
      {verifications.map((verification) => (
        <li className="pipeline-verification" key={verification.name}>
          <span className={verificationBadgeClass(verification.status)}>
            {verification.status === "succeeded" ? "✓" : "✗"}
          </span>
          {verification.name}
          {verification.exit_code !== null ? (
            <span className="ai-provider-card__hint">(código {verification.exit_code})</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

function QaBody({ verifications }: { verifications: Verification[] }) {
  const failed = verifications.filter((v) => v.status !== "succeeded");
  return (
    <p className="agent-result__counts">
      {failed.length === 0
        ? `QA evaluó ${verifications.length} verificaciones: todas pasaron.`
        : `QA detectó ${failed.length} de ${verifications.length} verificaciones sin pasar: ${failed
            .map((v) => v.name)
            .join(", ")}.`}
    </p>
  );
}

function ReviewerBody({ pipeline }: { pipeline: Pipeline }) {
  if (!pipeline.report) {
    return <p className="project-card__empty">El revisor no dejó informe.</p>;
  }
  return (
    <div>
      <h5 className="agent-result__subtitle">Informe · {pipeline.report.path}</h5>
      <div className="pipeline-report">{renderMarkdown(pipeline.report.markdown)}</div>
    </div>
  );
}
