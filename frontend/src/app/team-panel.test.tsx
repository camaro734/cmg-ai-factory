import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TeamPanel } from "./team-panel";
import type { TeamResponse, TeamRoleView } from "@/lib/team";
import type { AIProvider, ProviderModelsResponse } from "@/types/api";

function jsonResponse(body: unknown, ok = true, status = 200) {
  return Promise.resolve({ ok, status, json: async () => body });
}

function role(overrides: Partial<TeamRoleView>): TeamRoleView {
  return {
    role: "reviewer",
    name: "Revisor",
    title: "Informe final",
    description: "Redacta el informe.",
    provider: "gemini",
    model: "gemini-3.1-pro-preview",
    execution: "llm_provider",
    provider_locked: false,
    writesCode: false,
    phase: "reviewer",
    pipelines_participated: 0,
    ...overrides,
  };
}

function teamResponse(): TeamResponse {
  return {
    roles: [
      role({
        role: "developer",
        name: "Developer",
        title: "Implementación",
        provider: "anthropic",
        model: "claude-sonnet-4-6",
        execution: "claude_code_adapter",
        provider_locked: true,
        writesCode: true,
        phase: "developer",
        pipelines_participated: 3,
      }),
      role({
        role: "designer",
        name: "Diseñador",
        title: "Diseño de interfaz",
        description: "Produce el mockup de una tarea visual.",
        provider: "anthropic",
        model: "claude-sonnet-4-6",
        execution: "llm_provider",
        provider_locked: false,
        writesCode: false,
        phase: null,
        pipelines_participated: null,
      }),
      role({}),
    ],
    total_pipelines: 4,
    participation_available: true,
  };
}

function aiProvider(providerId: string, overrides: Partial<AIProvider> = {}): AIProvider {
  return {
    provider_id: providerId,
    enabled: true,
    display_name: providerId,
    base_url: null,
    default_model: null,
    default_voice_id: null,
    default_voice_model: null,
    timeout_seconds: 30,
    max_retries: 2,
    has_credential: true,
    credential_updated_at: null,
    credential_hint: null,
    is_configured: true,
    requires_base_url: false,
    supports_voice_settings: false,
    last_test: null,
    updated_at: "",
    updated_by: "",
    ...overrides,
  };
}

const MODELS_AVAILABLE: ProviderModelsResponse = {
  available: true,
  models: [{ id: "gemini-3.1-pro-preview", display_name: "Gemini 3.1 Pro" }],
};
const MODELS_UNAVAILABLE: ProviderModelsResponse = { available: false, models: [] };

/** Enrutador de `fetch` por URL/método, para no depender del orden de llamada. */
function routeFetch(models: ProviderModelsResponse = MODELS_AVAILABLE) {
  return (url: string, init?: { method?: string }) => {
    if (url === "/api/team") {
      return jsonResponse(teamResponse());
    }
    if (url.startsWith("/api/providers/") && url.endsWith("/models")) {
      return jsonResponse(models);
    }
    if (url.startsWith("/api/team/") && init?.method === "PUT") {
      return jsonResponse({ role: "reviewer", provider: "gemini", model: "gemini-3.1-flash" });
    }
    return jsonResponse({}, false, 404);
  };
}

describe("TeamPanel", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("pinta los roles con el proveedor y modelo del backend", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockImplementation(routeFetch());

    render(<TeamPanel />);

    expect(await screen.findByText("Revisor")).toBeInTheDocument();
    expect(screen.getByText("Developer")).toBeInTheDocument();
    // Proveedor y modelo REALES (backend), no la vieja copia estática.
    expect(screen.getByText("Gemini")).toBeInTheDocument();
    expect(screen.getByText("gemini-3.1-pro-preview")).toBeInTheDocument();
    // Sin admin no hay edición.
    expect(screen.queryByRole("button", { name: "Editar" })).not.toBeInTheDocument();
  });

  it("pinta la tarjeta del Diseñador desde el catálogo real (ADR 0019)", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockImplementation(routeFetch());

    render(<TeamPanel />);

    expect(await screen.findByText("Diseñador")).toBeInTheDocument();
    expect(screen.getByText("Diseño de interfaz")).toBeInTheDocument();
  });

  it("muestra la participación reciente en pipelines", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockImplementation(routeFetch());

    render(<TeamPanel />);

    await waitFor(() =>
      expect(
        screen.getByText(
          (_, element) =>
            element?.classList.contains("team-card__participation") === true &&
            /Participó en 3 de 4 pipelines recientes\./.test(element.textContent ?? ""),
        ),
      ).toBeInTheDocument(),
    );
    expect(global.fetch).toHaveBeenCalledWith("/api/team");
  });

  it("un admin puede editar y reasignar un rol, releyendo el estado real", async () => {
    const fetchMock = vi.fn().mockImplementation(routeFetch());
    global.fetch = fetchMock as unknown as typeof fetch;
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<TeamPanel isAdmin providers={[aiProvider("google_gemini")]} />);

    const editButtons = await screen.findAllByRole("button", { name: "Editar" });
    fireEvent.click(editButtons[editButtons.length - 1]); // la tarjeta del revisor

    // El modo edición abre con su botón Guardar (estable frente a la carga del
    // selector de modelos, que pasa de texto a <select> al llegar el listado vivo).
    const save = await screen.findByRole("button", { name: "Guardar" });
    fireEvent.click(save);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/team/reviewer",
        expect.objectContaining({ method: "PUT" }),
      ),
    );
    // Tras guardar se relee el GET /api/team (no estado optimista a ciegas).
    await waitFor(() => {
      const teamCalls = fetchMock.mock.calls.filter((call) => call[0] === "/api/team");
      expect(teamCalls.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("developer: proveedor bloqueado y modelo por texto libre si no hay listado", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockImplementation(routeFetch(MODELS_UNAVAILABLE));

    render(<TeamPanel isAdmin providers={[aiProvider("google_gemini")]} />);

    const editButtons = await screen.findAllByRole("button", { name: "Editar" });
    fireEvent.click(editButtons[0]); // la tarjeta del developer

    const providerSelect = (await screen.findByLabelText("Proveedor")) as HTMLSelectElement;
    expect(providerSelect.disabled).toBe(true);
    // Sin listado vivo, el modelo es un campo de texto libre.
    const modelField = screen.getByLabelText("Modelo") as HTMLInputElement;
    expect(modelField.tagName).toBe("INPUT");
  });
});
