"use client";

import { useState } from "react";

import type {
  AppliedResolution,
  BlockResolution,
  ExecutionPlan,
  ResolutionOption,
} from "@/types/api";

/** Frase literal de aprobación reforzada (espejo del backend). Solo se exige al
 * desbloquear tal cual (ADR 0016). */
const HIGH_RISK_PHRASE = "Apruebo la ejecución de esta tarea de alto riesgo";

const OPTION_LABELS: Record<string, string> = {
  unblock_as_is: "Desbloquear y ejecutar",
  reformulate: "Reformular la tarea",
  split: "Trocear la tarea",
  keep_blocked: "Mantener el bloqueo",
};

function riskBadgeClass(risk: string): string {
  switch (risk) {
    case "low":
      return "badge badge--risk-low";
    case "medium":
      return "badge badge--risk-medium";
    case "high":
      return "badge badge--risk-high";
    default:
      return "badge badge--neutral";
  }
}

interface BlockResolutionPanelProps {
  description: string;
  projectHint: string;
  isAdmin: boolean;
  /** Un desbloqueo lanzó el pipeline: se sigue con su vista. */
  onUnblockLaunched: (executionId: string) => void;
  /** Una reformulación o troceo produjo un plan ejecutable nuevo: vuelve al flujo
   * normal con esa descripción y ese plan. `pendingNote` documenta lo que quedó
   * fuera en un troceo. */
  onReformulated: (plan: ExecutionPlan, description: string, pendingNote: string | null) => void;
}

/**
 * Resolución asistida de un plan bloqueado (ADR 0016). Solo para administración:
 * pide al backend que el agente de seguridad analice el bloqueo y proponga
 * opciones, las muestra como tarjetas seleccionables, y ejecuta la elegida
 * (desbloqueo, reformulación o troceo). El desbloqueo exige la confirmación de
 * alto riesgo; las demás no.
 */
export function BlockResolutionPanel({
  description,
  projectHint,
  isAdmin,
  onUnblockLaunched,
  onReformulated,
}: BlockResolutionPanelProps) {
  const [resolution, setResolution] = useState<BlockResolution | null>(null);
  const [selected, setSelected] = useState<ResolutionOption | null>(null);
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [phrase, setPhrase] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [keptNote, setKeptNote] = useState<string | null>(null);

  if (!isAdmin) {
    return (
      <div className="alert" role="note">
        Este plan está bloqueado por la política de seguridad. Solo un administrador puede
        resolverlo desde la interfaz.
      </div>
    );
  }

  async function analyze() {
    setLoading(true);
    setError(null);
    setKeptNote(null);
    try {
      const response = await fetch("/api/resolve-block", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ description, project_hint: projectHint }),
      });
      const result = (await response.json()) as BlockResolution | { error: string };
      if (!response.ok) {
        throw new Error("error" in result ? result.error : "No se ha podido analizar el bloqueo.");
      }
      const loaded = result as BlockResolution;
      setResolution(loaded);
      setSelected(loaded.options[0] ?? null);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setLoading(false);
    }
  }

  async function apply() {
    if (!selected || !resolution) {
      return;
    }
    setApplying(true);
    setError(null);
    try {
      const response = await fetch("/api/resolve-block/apply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          description,
          project_hint: projectHint,
          option: selected,
          options_offered: resolution.options.map((o) => o.type),
        }),
      });
      const applied = (await response.json()) as AppliedResolution | { error: string };
      if (!response.ok) {
        throw new Error("error" in applied ? applied.error : "No se ha podido aplicar la opción.");
      }
      await handleApplied(applied as AppliedResolution);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error al aplicar.");
    } finally {
      setApplying(false);
    }
  }

  async function handleApplied(applied: AppliedResolution) {
    if (!selected) {
      return;
    }
    if (applied.action === "kept_blocked" || !applied.executable_plan) {
      setKeptNote(applied.pending_note);
      return;
    }
    if (selected.type === "unblock_as_is") {
      // Desbloqueo: el plan resultante es de riesgo alto; se lanza con la
      // confirmación reforzada que el administrador acaba de escribir.
      await launchPipeline(description, applied.executable_plan, {
        unblocked: true,
        justification: selected.justification ?? "Desbloqueo autorizado por un administrador.",
      });
      return;
    }
    // Reformulación o troceo: vuelve al flujo normal con la descripción segura y
    // su plan; el usuario lo ejecuta con las reglas de siempre.
    const newDescription =
      selected.type === "reformulate"
        ? selected.reformulated_description ?? description
        : selected.safe_description ?? description;
    onReformulated(applied.executable_plan, newDescription, applied.pending_note);
  }

  async function launchPipeline(
    launchDescription: string,
    plan: ExecutionPlan,
    unblock: { unblocked: boolean; justification: string },
  ) {
    const response = await fetch("/api/execute/pipeline", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        work_request_id: plan.work_request_id,
        description: launchDescription,
        project_hint: plan.project,
        plan_fingerprint: plan.plan_fingerprint,
        risk: plan.risk,
        confirmed: true,
        confirmation_phrase: phrase,
        unblocked: unblock.unblocked,
        unblock_justification: unblock.justification,
      }),
    });
    const result = (await response.json()) as { execution_id: string } | { error: string };
    if (!response.ok) {
      throw new Error("error" in result ? result.error : "No se ha podido lanzar el pipeline.");
    }
    onUnblockLaunched((result as { execution_id: string }).execution_id);
  }

  if (!resolution) {
    return (
      <div className="agent-result__section">
        <p className="plan-result__hint">
          La fábrica puede analizar por qué se bloqueó y proponerte cómo resolverlo.
        </p>
        <div className="form-actions">
          <button type="button" className="button" onClick={analyze} disabled={loading}>
            {loading ? "Analizando el bloqueo…" : "Analizar y proponer soluciones"}
          </button>
        </div>
        {error ? (
          <div className="alert alert--error alert--spaced" role="alert">
            {error}
          </div>
        ) : null}
      </div>
    );
  }

  const isUnblock = selected?.type === "unblock_as_is";
  const unblockBlocked = isUnblock && (!confirmed || phrase !== HIGH_RISK_PHRASE);
  const isKeep = selected?.type === "keep_blocked";

  return (
    <div className="agent-result__section">
      <h5 className="agent-result__subtitle">Cómo resolverlo</h5>
      <p className="plan-result__hint">{resolution.business_reason}</p>

      <div className="refine__choices">
        {resolution.options.map((option) => (
          <label
            key={option.type}
            className={
              selected?.type === option.type
                ? "refine__choice refine__choice--active"
                : "refine__choice"
            }
          >
            <input
              type="radio"
              name="resolution-option"
              checked={selected?.type === option.type}
              onChange={() => {
                setSelected(option);
                setKeptNote(null);
              }}
            />
            <span className="refine__choice-tag">
              {OPTION_LABELS[option.type] ?? option.type}{" "}
              <span className={riskBadgeClass(option.risk)}>{option.risk}</span>
            </span>
            <span className="refine__choice-text">{option.implication}</span>
            {option.reformulated_description ? (
              <span className="refine__choice-text">
                <strong>Nueva tarea:</strong> {option.reformulated_description}
              </span>
            ) : null}
            {option.safe_description ? (
              <span className="refine__choice-text">
                <strong>Parte ejecutable:</strong> {option.safe_description}
              </span>
            ) : null}
          </label>
        ))}
      </div>

      {isUnblock ? (
        <div className="high-risk-confirmation">
          <div className="alert alert--warning" role="note">
            Desbloquear es un acto de administración: se ejecuta como riesgo alto y queda
            registrado en auditoría con tu justificación.
          </div>
          <label className="high-risk-confirmation__checkbox">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(event) => setConfirmed(event.target.checked)}
            />
            Confirmo que la tarea solo referencia secretos, no los crea ni los modifica.
          </label>
          <div className="form-field">
            <label htmlFor="unblock-phrase">
              Escribe exactamente: <strong>{HIGH_RISK_PHRASE}</strong>
            </label>
            <input
              id="unblock-phrase"
              type="text"
              value={phrase}
              onChange={(event) => setPhrase(event.target.value)}
              autoComplete="off"
            />
          </div>
        </div>
      ) : null}

      {keptNote ? (
        <div className="alert alert--spaced" role="note">
          {keptNote}
        </div>
      ) : null}

      {!isKeep ? (
        <div className="form-actions">
          <button
            type="button"
            className="button button--accent"
            onClick={apply}
            disabled={applying || !selected || unblockBlocked}
          >
            {applying
              ? "Aplicando…"
              : isUnblock
                ? "Desbloquear y ejecutar"
                : "Aplicar y continuar"}
          </button>
        </div>
      ) : null}

      {error ? (
        <div className="alert alert--error alert--spaced" role="alert">
          {error}
        </div>
      ) : null}
    </div>
  );
}
