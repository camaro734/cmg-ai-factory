"use client";

import { useCallback, useEffect, useState } from "react";

import { formatDuration } from "@/lib/format";
import { renderMarkdown } from "@/lib/markdown";
import type {
  Pipeline,
  PipelinePhase,
  PipelinePhaseName,
  PipelinePhaseStatus,
} from "@/types/api";

const POLL_INTERVAL_MS = 2500;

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
  awaiting_approval: "Esperando aprobación",
  security_vetoed: "Vetado por seguridad",
  failed: "Fallido",
};

/** Estados globales terminales: al llegar a uno se deja de sondear (espejo de
 * `TERMINAL_PIPELINE_STATUSES` en el backend). */
const TERMINAL_STATUSES = new Set(["awaiting_approval", "security_vetoed", "failed"]);

function pipelineStatusBadgeClass(status: string): string {
  switch (status) {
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
    case "delivery":
      return pipeline.pull_request !== null;
    default:
      return false;
  }
}

interface PipelineViewProps {
  executionId: string;
}

/**
 * Vista de pipeline por ejecución (ADR 0014): sondea
 * `GET /api/executions/{id}/pipeline` y dibuja la línea de fases con su estado y
 * duración. Cada fase con contenido se expande para ver el detalle: hallazgos
 * de seguridad, resultados de verificaciones, el informe del revisor renderizado
 * y el enlace al Pull Request. Se detiene sola al llegar a un estado terminal.
 */
export function PipelineView({ executionId }: PipelineViewProps) {
  const [pipeline, setPipeline] = useState<Pipeline | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);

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
      </div>

      {pipeline.failure_reason ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {pipeline.failure_reason}
        </div>
      ) : null}

      <div className="pipeline__timeline">
        {pipeline.phases.map((phase, index) => (
          <PhaseRow key={phase.name} pipeline={pipeline} phase={phase} index={index} />
        ))}
      </div>

      {pipeline.pull_request ? (
        <p className="plan-result__hint plan-result__execute">
          Pull Request #{pipeline.pull_request.number}:{" "}
          <a href={pipeline.pull_request.url} target="_blank" rel="noreferrer">
            {pipeline.pull_request.title}
          </a>
        </p>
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
  );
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
      return <DeveloperBody pipeline={pipeline} />;
    case "security":
      return <SecurityBody pipeline={pipeline} />;
    case "verifications":
      return <VerificationsBody pipeline={pipeline} />;
    case "qa":
      return <QaBody pipeline={pipeline} />;
    case "reviewer":
      return <ReviewerBody pipeline={pipeline} />;
    case "delivery":
      return <DeliveryBody pipeline={pipeline} />;
    default:
      return null;
  }
}

function DeveloperBody({ pipeline }: { pipeline: Pipeline }) {
  const changes = pipeline.changes;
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

function SecurityBody({ pipeline }: { pipeline: Pipeline }) {
  const security = pipeline.security;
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

function VerificationsBody({ pipeline }: { pipeline: Pipeline }) {
  if (pipeline.verifications.length === 0) {
    return <p className="project-card__empty">No se declararon verificaciones.</p>;
  }
  return (
    <ul className="pipeline-verifications">
      {pipeline.verifications.map((verification) => (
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

function QaBody({ pipeline }: { pipeline: Pipeline }) {
  const failed = pipeline.verifications.filter((v) => v.status !== "succeeded");
  return (
    <p className="agent-result__counts">
      {failed.length === 0
        ? `QA evaluó ${pipeline.verifications.length} verificaciones: todas pasaron.`
        : `QA detectó ${failed.length} de ${pipeline.verifications.length} verificaciones sin pasar: ${failed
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

function DeliveryBody({ pipeline }: { pipeline: Pipeline }) {
  if (!pipeline.pull_request) {
    return <p className="project-card__empty">Entrega sin Pull Request.</p>;
  }
  const pr = pipeline.pull_request;
  return (
    <p className="agent-result__counts">
      Pull Request #{pr.number}:{" "}
      <a href={pr.url} target="_blank" rel="noreferrer">
        {pr.title}
      </a>{" "}
      <span className="ai-provider-card__hint">({pr.branch})</span>
    </p>
  );
}
