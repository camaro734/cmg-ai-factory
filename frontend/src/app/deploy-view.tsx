"use client";

import { useCallback, useEffect, useState } from "react";

import type { DeployPhase, DeployRun } from "@/types/api";

const POLL_INTERVAL_MS = 2500;

const PHASE_LABELS: Record<string, string> = {
  drain: "Drenar (esperar pipelines en vuelo)",
  pull: "Traer los cambios (git pull)",
  dependencies: "Dependencias",
  migrations: "Migraciones",
  frontend_build: "Construir el frontend",
  restart: "Reiniciar servicios",
  healthcheck: "Comprobar salud",
  rollback: "Reversión",
};

const STATUS_LABELS: Record<string, string> = {
  running: "Desplegando",
  succeeded: "Desplegado",
  rolled_back: "Revertido (servicio sano)",
  failed: "Fallido",
};

const TERMINAL = new Set(["succeeded", "rolled_back", "failed"]);

function statusBadgeClass(status: string): string {
  switch (status) {
    case "succeeded":
      return "badge badge--risk-low";
    case "rolled_back":
      return "badge badge--risk-medium";
    case "failed":
      return "badge badge--risk-high";
    default:
      return "badge badge--accent";
  }
}

function phaseGlyph(status: string): string {
  switch (status) {
    case "succeeded":
      return "✓";
    case "failed":
      return "!";
    case "skipped":
      return "–";
    case "running":
      return "…";
    default:
      return "·";
  }
}

interface DeployViewProps {
  deployId: string;
}

/**
 * Vista del autodespliegue (ADR 0017): sondea `GET /api/deploys/{id}` y dibuja las
 * fases con su estado y el log redactado. Se detiene sola al llegar a un estado
 * terminal. Es "una fase más del pipeline, visible con su estado".
 */
export function DeployView({ deployId }: DeployViewProps) {
  const [deploy, setDeploy] = useState<DeployRun | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fetchDeploy = useCallback(async (): Promise<DeployRun | null> => {
    try {
      const response = await fetch(`/api/deploys/${encodeURIComponent(deployId)}`);
      const result = (await response.json()) as DeployRun | { error: string };
      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se ha podido consultar el despliegue.");
      }
      setError(null);
      const loaded = result as DeployRun;
      setDeploy(loaded);
      return loaded;
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Error al consultar el despliegue.");
      return null;
    }
  }, [deployId]);

  useEffect(() => {
    setDeploy(null);
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;
    async function poll() {
      if (cancelled) return;
      const result = await fetchDeploy();
      if (!cancelled && result && TERMINAL.has(result.status) && timer) {
        clearInterval(timer);
        timer = null;
      }
    }
    poll();
    timer = setInterval(poll, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
    };
  }, [deployId, fetchDeploy]);

  return (
    <section className="panel" aria-labelledby="deploy-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="deploy-heading">Despliegue a producción</h2>
          <p className="panel__subtitle">
            La fábrica lleva el cambio a producción sola. Si algo falla, revierte y deja el
            servicio en pie.
          </p>
        </div>
        {deploy ? (
          <span className={statusBadgeClass(deploy.status)}>
            {STATUS_LABELS[deploy.status] ?? deploy.status}
          </span>
        ) : null}
      </div>

      {error ? (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      ) : null}

      {deploy ? (
        <>
          {deploy.failure_reason ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {deploy.failure_reason}
            </div>
          ) : null}

          <div className="pipeline__timeline">
            {deploy.phases.map((phase) => (
              <DeployPhaseRow key={phase.name} phase={phase} />
            ))}
          </div>

          {deploy.log.length > 0 ? (
            <div className="agent-result__section">
              <h5 className="agent-result__subtitle">Registro</h5>
              <pre className="deploy-log">{deploy.log.join("\n")}</pre>
            </div>
          ) : null}
        </>
      ) : error ? null : (
        <p className="plan-result__hint">Consultando el despliegue…</p>
      )}
    </section>
  );
}

function DeployPhaseRow({ phase }: { phase: DeployPhase }) {
  return (
    <div className="pipeline-phase pipeline-phase--static">
      <div className="pipeline-phase__summary">
        <span
          className={`pipeline-phase__marker pipeline-phase__marker--${phase.status}`}
          aria-hidden="true"
        >
          {phaseGlyph(phase.status)}
        </span>
        <span className="pipeline-phase__info">
          <span className="pipeline-phase__name">{PHASE_LABELS[phase.name] ?? phase.name}</span>
          {phase.detail ? <span className="pipeline-phase__detail">{phase.detail}</span> : null}
        </span>
      </div>
    </div>
  );
}
