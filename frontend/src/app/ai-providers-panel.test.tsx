import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AIProvidersPanel } from "./ai-providers-panel";
import type { AIProvider } from "@/types/api";

function buildProvider(overrides: Partial<AIProvider> = {}): AIProvider {
  return {
    provider_id: "openai",
    enabled: false,
    display_name: "OpenAI",
    base_url: "https://api.openai.com/v1",
    default_model: "gpt-4o-mini",
    default_voice_id: null,
    default_voice_model: null,
    timeout_seconds: 30,
    max_retries: 2,
    has_credential: false,
    credential_updated_at: null,
    is_configured: false,
    requires_base_url: false,
    supports_voice_settings: false,
    last_test: null,
    updated_at: "2026-07-01T10:00:00Z",
    updated_by: "system",
    ...overrides,
  };
}

describe("AIProvidersPanel", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("muestra el número de proveedores y su estado de solo lectura", () => {
    render(
      <AIProvidersPanel
        providers={[
          buildProvider({ provider_id: "openai", display_name: "OpenAI" }),
          buildProvider({
            provider_id: "elevenlabs",
            display_name: "ElevenLabs",
            has_credential: true,
            is_configured: true,
            supports_voice_settings: true,
          }),
        ]}
      />,
    );

    expect(screen.getByText("2 proveedores")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "OpenAI" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "ElevenLabs" })).toBeInTheDocument();
    // ElevenLabs admite voz: sus campos de voz deben estar presentes.
    expect(screen.getByLabelText("Identificador de voz")).toBeInTheDocument();
    // OpenAI no admite voz: no debe mostrar esos campos para esa tarjeta.
    expect(screen.queryAllByLabelText("Identificador de voz")).toHaveLength(1);
  });

  it("deshabilita 'Probar conexión' cuando no hay credencial guardada", () => {
    render(<AIProvidersPanel providers={[buildProvider({ has_credential: false })]} />);

    expect(screen.getByRole("button", { name: "Probar conexión" })).toBeDisabled();
  });

  it("guarda los cambios y muestra el mensaje de éxito", async () => {
    const updated = buildProvider({ enabled: true, display_name: "OpenAI actualizado" });
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: true,
      json: async () => updated,
    });

    render(<AIProvidersPanel providers={[buildProvider()]} />);

    const nameInput = screen.getByLabelText("Nombre visible");
    fireEvent.change(nameInput, { target: { value: "OpenAI actualizado" } });
    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() => expect(screen.getByText("Cambios guardados.")).toBeInTheDocument());

    expect(global.fetch).toHaveBeenCalledWith(
      "/api/admin/ai-providers/openai",
      expect.objectContaining({ method: "PUT" }),
    );
  });

  it("muestra un error cuando falla el guardado", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: false,
      json: async () => ({ error: "El timeout debe estar entre 1 y 120 segundos." }),
    });

    render(<AIProvidersPanel providers={[buildProvider()]} />);

    fireEvent.click(screen.getByRole("button", { name: "Guardar cambios" }));

    await waitFor(() =>
      expect(
        screen.getByText("El timeout debe estar entre 1 y 120 segundos."),
      ).toBeInTheDocument(),
    );
  });

  it("prueba la conexión y refleja el resultado en el estado de solo lectura", async () => {
    const tested = buildProvider({
      has_credential: true,
      is_configured: true,
      last_test: {
        tested_at: "2026-07-20T09:00:00Z",
        tested_by: "carlos@cmghidraulica.com",
        success: true,
        detail: "Conexión correcta.",
      },
    });
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: true,
      json: async () => tested,
    });

    render(<AIProvidersPanel providers={[buildProvider({ has_credential: true })]} />);

    fireEvent.click(screen.getByRole("button", { name: "Probar conexión" }));

    await waitFor(() => expect(screen.getByText("Correcta")).toBeInTheDocument());

    expect(global.fetch).toHaveBeenCalledWith(
      "/api/admin/ai-providers/openai/test",
      expect.objectContaining({ method: "POST" }),
    );
    expect(screen.getByText(/Conexión correcta\./)).toBeInTheDocument();
  });

  it("muestra un error cuando falla la prueba de conexión", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: false,
      json: async () => ({
        error: "Este proveedor no tiene una credencial configurada: no hay nada que probar.",
      }),
    });

    render(<AIProvidersPanel providers={[buildProvider({ has_credential: true })]} />);

    fireEvent.click(screen.getByRole("button", { name: "Probar conexión" }));

    await waitFor(() =>
      expect(
        screen.getByText(
          "Este proveedor no tiene una credencial configurada: no hay nada que probar.",
        ),
      ).toBeInTheDocument(),
    );
  });

  it("no muestra nada cuando no hay proveedores", () => {
    render(<AIProvidersPanel providers={[]} />);

    expect(screen.getByText("No hay proveedores configurados.")).toBeInTheDocument();
  });
});
