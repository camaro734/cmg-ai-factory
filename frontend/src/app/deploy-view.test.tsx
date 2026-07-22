import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DeployView } from "./deploy-view";
import type { DeployPhaseName, DeployRun } from "@/types/api";

const PHASES: DeployPhaseName[] = [
  "drain",
  "pull",
  "dependencies",
  "migrations",
  "frontend_build",
  "restart",
  "healthcheck",
  "rollback",
];

function buildDeploy(overrides: Partial<DeployRun> = {}): DeployRun {
  return {
    deploy_id: "deploy--1",
    status: "succeeded",
    trigger: "approval",
    triggered_by: "carlos@cmghidraulica.com",
    execution_id: "exec-1",
    from_commit: "abc",
    to_commit: "def",
    started_at: "2026-07-22T10:00:00Z",
    updated_at: "2026-07-22T10:05:00Z",
    finished_at: "2026-07-22T10:05:00Z",
    failure_reason: null,
    rolled_back: false,
    log: ["Actualizado a def."],
    phases: PHASES.map((name) => ({
      name,
      status: name === "rollback" ? "skipped" : "succeeded",
      detail: null,
      started_at: "2026-07-22T10:00:00Z",
      finished_at: "2026-07-22T10:00:05Z",
    })),
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

describe("DeployView", () => {
  const originalFetch = global.fetch;
  beforeEach(() => {
    global.fetch = vi.fn();
  });
  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("dibuja las fases del despliegue y su estado", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildDeploy()));

    render(<DeployView deployId="deploy--1" />);

    await waitFor(() => expect(screen.getByText("Desplegado")).toBeInTheDocument());
    expect(screen.getByText("Reiniciar servicios")).toBeInTheDocument();
    expect(screen.getByText("Actualizado a def.")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/deploys/deploy--1");
  });

  it("muestra el motivo y el estado revertido cuando el healthcheck falla", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(
      jsonResponse(
        buildDeploy({
          status: "rolled_back",
          rolled_back: true,
          failure_reason: "El servicio no respondió sano tras desplegar.",
        }),
      ),
    );

    render(<DeployView deployId="deploy--1" />);

    await waitFor(() =>
      expect(screen.getByText("Revertido (servicio sano)")).toBeInTheDocument(),
    );
    expect(
      screen.getByText("El servicio no respondió sano tras desplegar."),
    ).toBeInTheDocument();
  });
});
