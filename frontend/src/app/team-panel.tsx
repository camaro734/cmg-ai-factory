"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { TeamResponse, TeamRoleView } from "@/lib/team";
import type { AIProvider, ProviderModelsResponse } from "@/types/api";

/** Proveedores de LLM que un rol puede usar, con el `AIProviderId` del panel con
 * el que se listan sus modelos y se comprueba que están configurados. */
const LLM_PROVIDERS: { name: string; providerId: string; label: string }[] = [
  { name: "anthropic", providerId: "anthropic", label: "Anthropic" },
  { name: "openai", providerId: "openai", label: "OpenAI" },
  { name: "gemini", providerId: "google_gemini", label: "Google Gemini" },
  { name: "kimi", providerId: "moonshot_kimi", label: "Kimi" },
];

interface ProviderOption {
  name: string;
  providerId: string;
  label: string;
}

function providerIdFor(name: string): string | null {
  return LLM_PROVIDERS.find((p) => p.name === name)?.providerId ?? null;
}

function initials(name: string): string {
  return name.slice(0, 2).toUpperCase();
}

function providerLabel(provider: string): string {
  return provider.charAt(0).toUpperCase() + provider.slice(1);
}

interface TeamPanelProps {
  /** Solo un administrador ve y usa el modo edición. */
  isAdmin?: boolean;
  /** Proveedores del panel (solo se cargan para admin): filtran qué proveedores
   * activos con credencial pueden asignarse a un rol. */
  providers?: AIProvider[];
}

/**
 * Panel "Equipo": los roles reales de la fábrica (backend, ADR 0018) con su
 * proveedor y modelo, su participación reciente en pipelines (ADR 0014) y —para un
 * administrador— la edición en sitio de proveedor/modelo por rol.
 */
export function TeamPanel({ isAdmin = false, providers = [] }: TeamPanelProps) {
  const [roles, setRoles] = useState<TeamRoleView[]>([]);
  const [totalPipelines, setTotalPipelines] = useState<number | null>(null);

  const reload = useCallback(async () => {
    const response = await fetch("/api/team");
    if (!response.ok) {
      return;
    }
    const result = (await response.json()) as TeamResponse;
    setRoles(result.roles);
    setTotalPipelines(result.participation_available ? result.total_pipelines : null);
  }, []);

  useEffect(() => {
    reload().catch(() => {
      // El panel queda vacío si el backend no responde; no es fatal.
    });
  }, [reload]);

  // Solo los proveedores de LLM configurados y activos pueden asignarse a un rol.
  const availableProviders = useMemo<ProviderOption[]>(
    () =>
      LLM_PROVIDERS.filter((option) =>
        providers.some(
          (provider) =>
            provider.provider_id === option.providerId &&
            provider.is_configured &&
            provider.enabled,
        ),
      ),
    [providers],
  );

  return (
    <section className="panel" aria-labelledby="team-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="team-heading">Equipo</h2>
          <p className="panel__subtitle">
            Los roles de agentes de la fábrica, su modelo y su actividad reciente.
          </p>
        </div>
        <span className="badge badge--accent">
          {roles.length} {roles.length === 1 ? "rol" : "roles"}
        </span>
      </div>

      <div className="team-grid">
        {roles.map((role) => (
          <TeamCard
            key={role.role}
            role={role}
            isAdmin={isAdmin}
            availableProviders={availableProviders}
            totalPipelines={totalPipelines}
            onSaved={reload}
          />
        ))}
      </div>
    </section>
  );
}

interface TeamCardProps {
  role: TeamRoleView;
  isAdmin: boolean;
  availableProviders: ProviderOption[];
  totalPipelines: number | null;
  onSaved: () => Promise<void>;
}

function TeamCard({ role, isAdmin, availableProviders, totalPipelines, onSaved }: TeamCardProps) {
  const [editing, setEditing] = useState(false);
  const [provider, setProvider] = useState(role.provider);
  const [model, setModel] = useState(role.model);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState(false);
  const [models, setModels] = useState<ProviderModelsResponse>({ available: false, models: [] });

  // Carga el listado de modelos del proveedor elegido al abrir la edición o al
  // cambiar de proveedor. Si falla o no está disponible, el selector cae a texto
  // libre (models.available === false).
  useEffect(() => {
    if (!editing) {
      return;
    }
    const providerId = providerIdFor(provider);
    if (!providerId) {
      setModels({ available: false, models: [] });
      return;
    }
    let cancelled = false;
    fetch(`/api/providers/${encodeURIComponent(providerId)}/models`)
      .then((response) => (response.ok ? response.json() : { available: false, models: [] }))
      .then((data: ProviderModelsResponse) => {
        if (!cancelled) {
          setModels(data);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setModels({ available: false, models: [] });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [editing, provider]);

  function startEdit() {
    setProvider(role.provider);
    setModel(role.model);
    setError(null);
    setSuccess(false);
    setEditing(true);
  }

  function cancelEdit() {
    setEditing(false);
    setError(null);
  }

  async function handleSave() {
    if (!window.confirm(`¿Reasignar el rol ${role.name} a ${provider} / ${model}?`)) {
      return;
    }
    setSaving(true);
    setError(null);
    setSuccess(false);
    try {
      const response = await fetch(`/api/team/${encodeURIComponent(role.role)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, model }),
      });
      const result = (await response.json()) as { error?: string };
      if (!response.ok) {
        throw new Error(result.error ?? "No se ha podido reasignar el rol.");
      }
      // Relee el GET para reflejar el estado real, sin optimismo a ciegas.
      await onSaved();
      setSuccess(true);
      setEditing(false);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setSaving(false);
    }
  }

  // Opciones del selector de proveedor: los configurados y activos, más el actual
  // (para que siempre se vea seleccionado aunque ya no esté disponible).
  const providerOptions: ProviderOption[] = useMemo(() => {
    if (role.provider_locked) {
      return [{ name: "anthropic", providerId: "anthropic", label: "Anthropic" }];
    }
    const byName = new Map(availableProviders.map((option) => [option.name, option]));
    if (!byName.has(role.provider)) {
      byName.set(role.provider, {
        name: role.provider,
        providerId: providerIdFor(role.provider) ?? role.provider,
        label: providerLabel(role.provider),
      });
    }
    return [...byName.values()];
  }, [availableProviders, role.provider, role.provider_locked]);

  // El modelo actual siempre es una opción, aunque no venga en el listado vivo.
  const modelOptions = useMemo(() => {
    const ids = models.models.map((m) => m.id);
    return ids.includes(model)
      ? models.models
      : [{ id: model, display_name: null }, ...models.models];
  }, [models.models, model]);

  return (
    <article className="team-card">
      <div className="team-card__top">
        <span
          className={
            role.writesCode ? "team-card__avatar team-card__avatar--writes" : "team-card__avatar"
          }
          aria-hidden="true"
        >
          {initials(role.name)}
        </span>
        <div>
          <div className="team-card__role">{role.name}</div>
          <div className="team-card__title">{role.title}</div>
        </div>
      </div>

      <p className="team-card__desc">{role.description}</p>

      {editing ? (
        <div className="team-card__edit">
          <div className="form-field">
            <label htmlFor={`${role.role}-provider`}>Proveedor</label>
            <select
              id={`${role.role}-provider`}
              value={provider}
              disabled={role.provider_locked}
              onChange={(event) => setProvider(event.target.value)}
            >
              {providerOptions.map((option) => (
                <option key={option.name} value={option.name}>
                  {option.label}
                </option>
              ))}
            </select>
            {role.provider_locked ? (
              <p className="team-card__hint">
                Ejecuta con el Claude Code Adapter: el proveedor es fijo (Anthropic). Solo puedes
                cambiar el modelo.
              </p>
            ) : null}
          </div>

          <div className="form-field">
            <label htmlFor={`${role.role}-model`}>Modelo</label>
            {models.available ? (
              <select
                id={`${role.role}-model`}
                value={model}
                onChange={(event) => setModel(event.target.value)}
              >
                {modelOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.display_name ? `${option.display_name} (${option.id})` : option.id}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id={`${role.role}-model`}
                type="text"
                value={model}
                onChange={(event) => setModel(event.target.value)}
                placeholder="Identificador del modelo"
              />
            )}
          </div>

          {error ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {error}
            </div>
          ) : null}

          <div className="team-card__actions">
            <button
              type="button"
              className="button button--secondary"
              onClick={cancelEdit}
              disabled={saving}
            >
              Cancelar
            </button>
            <button
              type="button"
              className="button"
              onClick={handleSave}
              disabled={saving || model.trim().length === 0}
            >
              {saving ? "Guardando..." : "Guardar"}
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="team-card__model">
            <span className="team-card__chip">{providerLabel(role.provider)}</span>
            <span className="team-card__chip">{role.model}</span>
          </div>

          <div className="team-card__participation">
            {role.phase === null ? (
              "Actúa en la planificación, fuera del pipeline."
            ) : role.pipelines_participated === null ? (
              "Participación reciente no disponible."
            ) : totalPipelines && totalPipelines > 0 ? (
              <>
                Participó en <strong>{role.pipelines_participated}</strong> de {totalPipelines}{" "}
                pipelines recientes.
              </>
            ) : (
              "Aún sin pipelines recientes."
            )}
          </div>

          {success ? (
            <div className="alert alert--spaced" role="status">
              Rol actualizado.
            </div>
          ) : null}

          {isAdmin ? (
            <div className="team-card__actions">
              <button type="button" className="button button--secondary" onClick={startEdit}>
                Editar
              </button>
            </div>
          ) : null}
        </>
      )}
    </article>
  );
}
