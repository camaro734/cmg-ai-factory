"use client";

import { FormEvent, useMemo, useState } from "react";

import {
  type AIProviderFormState,
  buildUpdatePayload,
  formStateFromProvider,
  formatDateTime,
} from "@/lib/ai-providers/form";
import type { AIProvider } from "@/types/api";

const MIN_TIMEOUT_SECONDS = 1;
const MAX_TIMEOUT_SECONDS = 120;
const MIN_RETRIES = 0;
const MAX_RETRIES = 5;

interface AIProvidersPanelProps {
  providers: AIProvider[];
}

/** Panel de administración "Proveedores de IA". Exclusivo de administradores:
 * quien lo monta ya ha comprobado `role === "admin"` (ver `page.tsx`). Gestiona
 * la configuración y también la credencial: el secreto se envía a la ruta del
 * servidor, que lo reenvía al backend para cifrarlo. NUNCA vuelve al navegador:
 * lo único que se muestra es la pista (los últimos caracteres).
 *
 * Con hasta quince proveedores, las tarjetas son compactas y colapsables: cada
 * una es un `<details>` que muestra de un vistazo su estado (punto de color,
 * pista de credencial, última prueba) y solo despliega la configuración al
 * abrirla. Los ya configurados nacen abiertos; los que aún no lo están se
 * agrupan aparte y nacen cerrados, para no ocupar tres pantallas. */
export function AIProvidersPanel({ providers }: AIProvidersPanelProps) {
  const [items, setItems] = useState(providers);

  function handleUpdated(updated: AIProvider) {
    setItems((current) =>
      current.map((item) => (item.provider_id === updated.provider_id ? updated : item)),
    );
  }

  const { configured, pending, stats } = useMemo(() => {
    const configured = items.filter((item) => item.is_configured);
    const pending = items.filter((item) => !item.is_configured);
    return {
      configured,
      pending,
      stats: {
        configured: configured.length,
        withCredential: items.filter((item) => item.has_credential).length,
        enabled: items.filter((item) => item.enabled).length,
      },
    };
  }, [items]);

  return (
    <section className="panel" aria-labelledby="ai-providers-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="ai-providers-heading">Proveedores de IA</h2>
          <p className="panel__subtitle">
            Configuración y credenciales de los modelos disponibles.
          </p>
        </div>
        <span className="badge badge--accent">
          {items.length} {items.length === 1 ? "proveedor" : "proveedores"}
        </span>
      </div>

      {items.length === 0 ? (
        <p className="project-card__empty">No hay proveedores configurados.</p>
      ) : (
        <>
          <div className="ai-providers__summary">
            <div className="ai-providers__stat">
              <span className="ai-providers__stat-value">
                {stats.configured}/{items.length}
              </span>
              <span className="ai-providers__stat-label">Configurados</span>
            </div>
            <div className="ai-providers__stat">
              <span className="ai-providers__stat-value">{stats.withCredential}</span>
              <span className="ai-providers__stat-label">Con credencial</span>
            </div>
            <div className="ai-providers__stat">
              <span className="ai-providers__stat-value">{stats.enabled}</span>
              <span className="ai-providers__stat-label">Activados</span>
            </div>
          </div>

          {configured.length > 0 ? (
            <>
              <p className="ai-providers__group-title">Configurados</p>
              <div className="ai-provider-grid">
                {configured.map((provider) => (
                  <AIProviderCard
                    key={provider.provider_id}
                    provider={provider}
                    defaultOpen
                    onUpdated={handleUpdated}
                  />
                ))}
              </div>
            </>
          ) : null}

          {pending.length > 0 ? (
            <>
              <p className="ai-providers__group-title">
                Sin configurar ({pending.length})
              </p>
              <div className="ai-provider-grid">
                {pending.map((provider) => (
                  <AIProviderCard
                    key={provider.provider_id}
                    provider={provider}
                    defaultOpen={provider.has_credential}
                    onUpdated={handleUpdated}
                  />
                ))}
              </div>
            </>
          ) : null}
        </>
      )}
    </section>
  );
}

function statusDotClass(provider: AIProvider): string {
  if (provider.is_configured) {
    return "ai-provider-card__status-dot ai-provider-card__status-dot--configured";
  }
  if (provider.has_credential) {
    return "ai-provider-card__status-dot ai-provider-card__status-dot--partial";
  }
  return "ai-provider-card__status-dot ai-provider-card__status-dot--empty";
}

function statusWord(provider: AIProvider): string {
  if (provider.is_configured) {
    return "Configurado";
  }
  if (provider.has_credential) {
    return "Falta configuración";
  }
  return "Sin credencial";
}

function AIProviderCard({
  provider,
  defaultOpen,
  onUpdated,
}: {
  provider: AIProvider;
  defaultOpen: boolean;
  onUpdated: (updated: AIProvider) => void;
}) {
  const [form, setForm] = useState<AIProviderFormState>(() => formStateFromProvider(provider));
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [credential, setCredential] = useState("");
  const [credentialBusy, setCredentialBusy] = useState(false);
  const [credentialError, setCredentialError] = useState<string | null>(null);
  const [credentialSuccess, setCredentialSuccess] = useState<string | null>(null);

  function updateField<K extends keyof AIProviderFormState>(
    field: K,
    value: AIProviderFormState[K],
  ) {
    setForm((current) => ({ ...current, [field]: value }));
    setSaveSuccess(false);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setSaveError(null);
    setSaveSuccess(false);

    try {
      const response = await fetch(
        `/api/admin/ai-providers/${encodeURIComponent(provider.provider_id)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(buildUpdatePayload(form)),
        },
      );

      const result = (await response.json()) as AIProvider | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido guardar la configuración.",
        );
      }

      const updated = result as AIProvider;
      setForm(formStateFromProvider(updated));
      onUpdated(updated);
      setSaveSuccess(true);
    } catch (caught) {
      setSaveError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setSaving(false);
    }
  }

  async function handleTestConnection() {
    setTesting(true);
    setTestError(null);

    try {
      const response = await fetch(
        `/api/admin/ai-providers/${encodeURIComponent(provider.provider_id)}/test`,
        { method: "POST" },
      );

      const result = (await response.json()) as AIProvider | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido probar la conexión.",
        );
      }

      const updated = result as AIProvider;
      setForm(formStateFromProvider(updated));
      onUpdated(updated);
    } catch (caught) {
      setTestError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setTesting(false);
    }
  }

  async function handleSaveCredential(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCredentialBusy(true);
    setCredentialError(null);
    setCredentialSuccess(null);

    try {
      const response = await fetch(
        `/api/admin/ai-providers/${encodeURIComponent(provider.provider_id)}/credential`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ secret: credential }),
        },
      );

      const result = (await response.json()) as AIProvider | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido guardar la credencial.",
        );
      }

      const updated = result as AIProvider;
      setForm(formStateFromProvider(updated));
      onUpdated(updated);
      setCredential(""); // el secreto no se conserva en el estado del navegador
      setCredentialSuccess("Credencial guardada.");
    } catch (caught) {
      setCredentialError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setCredentialBusy(false);
    }
  }

  async function handleRemoveCredential() {
    setCredentialBusy(true);
    setCredentialError(null);
    setCredentialSuccess(null);

    try {
      const response = await fetch(
        `/api/admin/ai-providers/${encodeURIComponent(provider.provider_id)}/credential`,
        { method: "DELETE" },
      );

      const result = (await response.json()) as AIProvider | { error: string };

      if (!response.ok) {
        throw new Error(
          "error" in result ? result.error : "No se ha podido retirar la credencial.",
        );
      }

      const updated = result as AIProvider;
      setForm(formStateFromProvider(updated));
      onUpdated(updated);
      setCredentialSuccess("Credencial retirada.");
    } catch (caught) {
      setCredentialError(caught instanceof Error ? caught.message : "Ha ocurrido un error.");
    } finally {
      setCredentialBusy(false);
    }
  }

  return (
    <details className="ai-provider-card" open={defaultOpen}>
      <summary className="ai-provider-card__summary">
        <span className={statusDotClass(provider)} aria-hidden="true" />
        <span className="ai-provider-card__summary-main">
          <span className="ai-provider-card__summary-name">{provider.display_name}</span>
          <span className="ai-provider-card__summary-meta">
            <span>{statusWord(provider)}</span>
            {provider.credential_hint ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="ai-provider-card__hint-inline">
                  ····{provider.credential_hint}
                </span>
              </>
            ) : null}
            {provider.last_test ? (
              <>
                <span aria-hidden="true">·</span>
                <span
                  title={
                    provider.last_test.success
                      ? "Última prueba correcta"
                      : "Última prueba fallida"
                  }
                >
                  {provider.last_test.success ? "✓ probado" : "✗ prueba fallida"}
                </span>
              </>
            ) : null}
          </span>
        </span>
        <span
          className={provider.enabled ? "badge badge--approval-no" : "badge badge--neutral"}
        >
          {provider.enabled ? "Activado" : "Desactivado"}
        </span>
        <svg
          className="ai-provider-card__chevron"
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </summary>

      <div className="ai-provider-card__body">
        <div className="ai-provider-card__header">
          <h3>{provider.display_name}</h3>
        </div>

        <dl className="ai-provider-card__status">
          <div>
            <dt>Credencial guardada</dt>
            <dd>{provider.has_credential ? "Sí" : "No"}</dd>
          </div>
          <div>
            <dt>Credencial actualizada</dt>
            <dd>{formatDateTime(provider.credential_updated_at)}</dd>
          </div>
          <div>
            <dt>Configurado</dt>
            <dd>
              <span
                className={
                  provider.is_configured ? "badge badge--risk-low" : "badge badge--risk-medium"
                }
              >
                {provider.is_configured ? "Sí" : "No"}
              </span>
            </dd>
          </div>
          <div>
            <dt>Última prueba</dt>
            <dd>
              {provider.last_test ? (
                <>
                  <span
                    className={
                      provider.last_test.success
                        ? "badge badge--risk-low"
                        : "badge badge--risk-high"
                    }
                  >
                    {provider.last_test.success ? "Correcta" : "Fallida"}
                  </span>{" "}
                  <span className="ai-provider-card__hint">
                    {formatDateTime(provider.last_test.tested_at)} · {provider.last_test.detail}
                  </span>
                </>
              ) : (
                <span className="ai-provider-card__hint">Sin probar</span>
              )}
            </dd>
          </div>
        </dl>

        <form onSubmit={handleSaveCredential} className="ai-provider-card__credential">
          <div className="form-field">
            <label htmlFor={`${provider.provider_id}-credential`}>
              {provider.has_credential ? "Rotar credencial (API key)" : "Credencial (API key)"}
            </label>
            <input
              id={`${provider.provider_id}-credential`}
              type="password"
              autoComplete="off"
              value={credential}
              onChange={(event) => {
                setCredential(event.target.value);
                setCredentialSuccess(null);
              }}
              placeholder={provider.has_credential ? "Introduce una clave nueva" : "sk-..."}
            />
            <p className="ai-provider-card__hint">
              La clave se cifra en el servidor y nunca vuelve al navegador. Aquí solo se muestran
              sus últimos caracteres como pista.
            </p>
          </div>

          {credentialError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {credentialError}
            </div>
          ) : null}

          {credentialSuccess ? (
            <div className="alert alert--spaced" role="status">
              {credentialSuccess}
            </div>
          ) : null}

          <div className="ai-provider-card__actions">
            {provider.has_credential ? (
              <button
                type="button"
                className="button button--secondary"
                onClick={handleRemoveCredential}
                disabled={credentialBusy}
              >
                Quitar credencial
              </button>
            ) : null}

            <button
              type="submit"
              className="button"
              disabled={credentialBusy || credential.trim().length === 0}
            >
              {credentialBusy
                ? "Guardando..."
                : provider.has_credential
                  ? "Rotar"
                  : "Guardar credencial"}
            </button>
          </div>
        </form>

        <form onSubmit={handleSubmit} className="ai-provider-card__form">
          <label className="ai-provider-card__checkbox">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(event) => updateField("enabled", event.target.checked)}
            />
            Activado
          </label>

          <div className="form-field">
            <label htmlFor={`${provider.provider_id}-display-name`}>Nombre visible</label>
            <input
              id={`${provider.provider_id}-display-name`}
              type="text"
              value={form.display_name}
              onChange={(event) => updateField("display_name", event.target.value)}
              required
            />
          </div>

          <div className="form-field">
            <label htmlFor={`${provider.provider_id}-base-url`}>
              URL base{provider.requires_base_url ? " (obligatoria para activarse)" : ""}
            </label>
            <input
              id={`${provider.provider_id}-base-url`}
              type="text"
              value={form.base_url}
              onChange={(event) => updateField("base_url", event.target.value)}
              placeholder="https://..."
            />
          </div>

          <div className="form-field">
            <label htmlFor={`${provider.provider_id}-default-model`}>Modelo por defecto</label>
            <input
              id={`${provider.provider_id}-default-model`}
              type="text"
              value={form.default_model}
              onChange={(event) => updateField("default_model", event.target.value)}
            />
          </div>

          {provider.supports_voice_settings ? (
            <>
              <div className="form-field">
                <label htmlFor={`${provider.provider_id}-voice-id`}>Identificador de voz</label>
                <input
                  id={`${provider.provider_id}-voice-id`}
                  type="text"
                  value={form.default_voice_id}
                  onChange={(event) => updateField("default_voice_id", event.target.value)}
                />
              </div>

              <div className="form-field">
                <label htmlFor={`${provider.provider_id}-voice-model`}>Modelo de voz</label>
                <input
                  id={`${provider.provider_id}-voice-model`}
                  type="text"
                  value={form.default_voice_model}
                  onChange={(event) => updateField("default_voice_model", event.target.value)}
                />
              </div>
            </>
          ) : null}

          <div className="ai-provider-card__row">
            <div className="form-field">
              <label htmlFor={`${provider.provider_id}-timeout`}>Timeout (segundos)</label>
              <input
                id={`${provider.provider_id}-timeout`}
                type="number"
                min={MIN_TIMEOUT_SECONDS}
                max={MAX_TIMEOUT_SECONDS}
                value={form.timeout_seconds}
                onChange={(event) => updateField("timeout_seconds", event.target.value)}
                required
              />
            </div>

            <div className="form-field">
              <label htmlFor={`${provider.provider_id}-retries`}>Reintentos</label>
              <input
                id={`${provider.provider_id}-retries`}
                type="number"
                min={MIN_RETRIES}
                max={MAX_RETRIES}
                value={form.max_retries}
                onChange={(event) => updateField("max_retries", event.target.value)}
                required
              />
            </div>
          </div>

          {saveError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {saveError}
            </div>
          ) : null}

          {saveSuccess ? (
            <div className="alert alert--spaced" role="status">
              Cambios guardados.
            </div>
          ) : null}

          <div className="ai-provider-card__actions">
            <button
              type="button"
              className="button button--secondary"
              onClick={handleTestConnection}
              disabled={testing || !provider.has_credential}
              title={
                provider.has_credential
                  ? undefined
                  : "Este proveedor no tiene una credencial configurada."
              }
            >
              {testing ? "Probando conexión..." : "Probar conexión"}
            </button>

            <button type="submit" className="button" disabled={saving}>
              {saving ? "Guardando..." : "Guardar cambios"}
            </button>
          </div>

          {testError ? (
            <div className="alert alert--error alert--spaced" role="alert">
              {testError}
            </div>
          ) : null}
        </form>
      </div>
    </details>
  );
}
