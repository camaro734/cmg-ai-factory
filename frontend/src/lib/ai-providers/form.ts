import type { AIProvider, UpdateAIProviderSettingsRequest } from "@/types/api";

/** Estado editable de la tarjeta de un proveedor. Todo en texto: los números
 * viven como cadena mientras se editan para no perder lo que el usuario está
 * escribiendo (p. ej. un campo vacío momentáneo). */
export interface AIProviderFormState {
  enabled: boolean;
  display_name: string;
  base_url: string;
  default_model: string;
  default_voice_id: string;
  default_voice_model: string;
  timeout_seconds: string;
  max_retries: string;
}

export function formStateFromProvider(provider: AIProvider): AIProviderFormState {
  return {
    enabled: provider.enabled,
    display_name: provider.display_name,
    base_url: provider.base_url ?? "",
    default_model: provider.default_model ?? "",
    default_voice_id: provider.default_voice_id ?? "",
    default_voice_model: provider.default_voice_model ?? "",
    timeout_seconds: String(provider.timeout_seconds),
    max_retries: String(provider.max_retries),
  };
}

function blankToNull(value: string): string | null {
  const trimmed = value.trim();
  return trimmed.length === 0 ? null : trimmed;
}

/** Construye el cuerpo de `PUT .../ai-providers/{id}`. Nunca incluye una
 * credencial: eso queda fuera de esta fase (ver `types/api.ts`). */
export function buildUpdatePayload(form: AIProviderFormState): UpdateAIProviderSettingsRequest {
  return {
    enabled: form.enabled,
    display_name: form.display_name.trim(),
    base_url: blankToNull(form.base_url),
    default_model: blankToNull(form.default_model),
    default_voice_id: blankToNull(form.default_voice_id),
    default_voice_model: blankToNull(form.default_voice_model),
    timeout_seconds: Number.parseInt(form.timeout_seconds, 10),
    max_retries: Number.parseInt(form.max_retries, 10),
  };
}

export function formatDateTime(value: string | null): string {
  if (!value) {
    return "—";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return "—";
  }
  return parsed.toLocaleString("es-ES", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}
