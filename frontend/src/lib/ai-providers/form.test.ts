import { describe, expect, it } from "vitest";

import { buildUpdatePayload, formStateFromProvider, formatDateTime } from "./form";
import type { AIProvider } from "@/types/api";

function baseProvider(overrides: Partial<AIProvider> = {}): AIProvider {
  return {
    provider_id: "openai",
    enabled: true,
    display_name: "OpenAI",
    base_url: "https://api.openai.com/v1",
    default_model: "gpt-4o-mini",
    default_voice_id: null,
    default_voice_model: null,
    timeout_seconds: 30,
    max_retries: 2,
    has_credential: true,
    credential_updated_at: "2026-07-01T10:00:00Z",
    credential_hint: "ABCD",
    is_configured: true,
    requires_base_url: false,
    supports_voice_settings: false,
    last_test: null,
    updated_at: "2026-07-01T10:00:00Z",
    updated_by: "carlos@cmghidraulica.com",
    ...overrides,
  };
}

describe("formStateFromProvider", () => {
  it("convierte los nulos a cadena vacía y los números a texto", () => {
    const form = formStateFromProvider(
      baseProvider({ base_url: null, default_model: null, timeout_seconds: 45, max_retries: 3 }),
    );

    expect(form).toEqual({
      enabled: true,
      display_name: "OpenAI",
      base_url: "",
      default_model: "",
      default_voice_id: "",
      default_voice_model: "",
      timeout_seconds: "45",
      max_retries: "3",
    });
  });
});

describe("buildUpdatePayload", () => {
  it("recorta espacios y convierte cadenas vacías a null", () => {
    const payload = buildUpdatePayload({
      enabled: false,
      display_name: "  OpenAI  ",
      base_url: "   ",
      default_model: "gpt-4o-mini",
      default_voice_id: "",
      default_voice_model: "",
      timeout_seconds: "20",
      max_retries: "1",
    });

    expect(payload).toEqual({
      enabled: false,
      display_name: "OpenAI",
      base_url: null,
      default_model: "gpt-4o-mini",
      default_voice_id: null,
      default_voice_model: null,
      timeout_seconds: 20,
      max_retries: 1,
    });
  });
});

describe("formatDateTime", () => {
  it("devuelve un guion cuando no hay fecha", () => {
    expect(formatDateTime(null)).toBe("—");
  });

  it("devuelve un guion cuando la fecha no es válida", () => {
    expect(formatDateTime("no-es-una-fecha")).toBe("—");
  });

  it("formatea una fecha ISO válida", () => {
    const formatted = formatDateTime("2026-07-01T10:00:00Z");
    expect(formatted).not.toBe("—");
    expect(formatted.length).toBeGreaterThan(0);
  });
});
