import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TeamPanel } from "./team-panel";
import { TEAM_ROSTER, type TeamResponse } from "@/lib/team";

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

function buildTeamResponse(): TeamResponse {
  return {
    roles: TEAM_ROSTER.map((role) => ({
      ...role,
      pipelines_participated: role.phase === "developer" ? 3 : role.phase === null ? null : 0,
    })),
    total_pipelines: 4,
    participation_available: true,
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

  it("pinta el catálogo de roles con su proveedor y modelo de inmediato", () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildTeamResponse()));

    render(<TeamPanel />);

    // El catálogo estático se ve sin esperar a la consulta de participación.
    expect(screen.getByText("Developer")).toBeInTheDocument();
    expect(screen.getByText("Seguridad")).toBeInTheDocument();
    expect(screen.getByText("Revisor")).toBeInTheDocument();
    // Cada rol declara su modelo (agents/<rol>/agent.yaml).
    expect(screen.getAllByText("claude-opus-4-8").length).toBeGreaterThan(0);
    expect(screen.getAllByText("claude-sonnet-5").length).toBeGreaterThan(0);
  });

  it("muestra la participación reciente en pipelines cuando llega la consulta", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildTeamResponse()));

    render(<TeamPanel />);

    // El texto se reparte entre nodos (la cifra va en <strong>): se comprueba
    // sobre el contenido completo del bloque de participación del developer.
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
    // El CTO actúa fuera del pipeline: no muestra recuento de participación.
    expect(screen.getByText("Actúa en la planificación, fuera del pipeline.")).toBeInTheDocument();
  });
});
