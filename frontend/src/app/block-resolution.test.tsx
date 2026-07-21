import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { BlockResolutionPanel } from "./block-resolution";
import type { BlockResolution } from "@/types/api";

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

const RESOLUTION: BlockResolution = {
  business_reason: "La tarea toca credenciales.",
  options: [
    {
      type: "reformulate",
      title: "Reformular",
      implication: "Lee del cofre sin mutarlas.",
      risk: "high",
      justification: null,
      reformulated_description: "Lee las credenciales del cofre como configuración",
      safe_description: null,
      pending_note: null,
    },
    {
      type: "keep_blocked",
      title: "Mantener",
      implication: "No es viable tal cual.",
      risk: "high",
      justification: null,
      reformulated_description: null,
      safe_description: null,
      pending_note: null,
    },
  ],
};

describe("BlockResolutionPanel", () => {
  const originalFetch = global.fetch;
  beforeEach(() => {
    global.fetch = vi.fn();
  });
  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("un no-admin no puede resolver el bloqueo", () => {
    render(
      <BlockResolutionPanel
        description="Modifica las credenciales"
        projectHint="demo"
        isAdmin={false}
        onUnblockLaunched={vi.fn()}
        onReformulated={vi.fn()}
      />,
    );
    expect(screen.getByText(/Solo un administrador/)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Analizar y proponer soluciones" }),
    ).not.toBeInTheDocument();
  });

  it("un admin analiza el bloqueo y ve las opciones como tarjetas", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(RESOLUTION));

    render(
      <BlockResolutionPanel
        description="Modifica las credenciales"
        projectHint="demo"
        isAdmin={true}
        onUnblockLaunched={vi.fn()}
        onReformulated={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Analizar y proponer soluciones" }));

    await waitFor(() => expect(screen.getByText("La tarea toca credenciales.")).toBeInTheDocument());
    expect(screen.getByText("Lee del cofre sin mutarlas.")).toBeInTheDocument();
    expect(screen.getByText("No es viable tal cual.")).toBeInTheDocument();
  });

  it("aplicar una reformulación devuelve el plan nuevo al flujo normal", async () => {
    const onReformulated = vi.fn();
    const executablePlan = {
      work_request_id: "wr-new",
      project: "demo",
      risk: "high",
      plan_fingerprint: "fp-new",
      classification_rule: "Tema sensible",
      block_category: null,
    };
    (global.fetch as ReturnType<typeof vi.fn>)
      .mockReturnValueOnce(jsonResponse(RESOLUTION))
      .mockReturnValueOnce(
        jsonResponse({
          action: "reformulated",
          executable_plan: executablePlan,
          unblocked: false,
          pending_note: null,
        }),
      );

    render(
      <BlockResolutionPanel
        description="Modifica las credenciales"
        projectHint="demo"
        isAdmin={true}
        onUnblockLaunched={vi.fn()}
        onReformulated={onReformulated}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Analizar y proponer soluciones" }));
    await waitFor(() =>
      expect(screen.getByText("Lee del cofre sin mutarlas.")).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Aplicar y continuar" }));

    await waitFor(() => expect(onReformulated).toHaveBeenCalledTimes(1));
    expect(onReformulated.mock.calls[0][1]).toBe("Lee las credenciales del cofre como configuración");
  });
});
