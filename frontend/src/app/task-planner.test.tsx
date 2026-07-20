import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TaskPlanner } from "./task-planner";
import type { ExecutionPlan, Project } from "@/types/api";

const PROJECTS: Project[] = [
  { key: "demo", name: "Demo", languages: [], frameworks: [], uses_docker: false, capabilities: [] },
];

function buildPlan(overrides: Partial<ExecutionPlan> = {}): ExecutionPlan {
  return {
    work_request_id: "wr-1",
    project: "demo",
    agent: "backend",
    provider: "anthropic",
    model: "claude-sonnet-5",
    risk: "low",
    requires_human_approval: false,
    steps: [{ order: 1, description: "Añadir la pantalla de seguimiento", kind: "code" }],
    rationale: [],
    unblock_condition: null,
    affected_areas: [],
    required_security_measures: [],
    plan_fingerprint: "fp-1",
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

/** Enruta el `fetch` global según el prefijo de la URL solicitada. */
function mockRoutedFetch(routes: Record<string, () => Promise<unknown>>) {
  global.fetch = vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    const match = Object.keys(routes).find((prefix) => url.startsWith(prefix));
    if (!match) {
      throw new Error(`Sin mock configurado para ${url}`);
    }
    return routes[match]();
  }) as unknown as typeof fetch;
}

const NO_RECENT_EXECUTIONS = () => jsonResponse({ executions: [] });

describe("TaskPlanner", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    window.history.replaceState(null, "", "/");
    window.localStorage.clear();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    window.history.replaceState(null, "", "/");
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("lanza el agente por la ruta asíncrona y muestra el seguimiento de inmediato", async () => {
    mockRoutedFetch({
      "/api/plan": () => jsonResponse(buildPlan()),
      "/api/execute/status": () =>
        jsonResponse({
          execution_id: "exec-1",
          phase: "running_agent",
          agent_run_id: "run-1",
          agent_run_status: "running",
          started_at: "2026-07-20T10:00:00Z",
          finished_at: null,
          duration_ms: null,
          exit_code: null,
          changes: null,
          pull_request: null,
          error: null,
          warnings: [],
          model: "claude-sonnet-5",
        }),
      "/api/execute": () =>
        jsonResponse({
          execution: { execution_id: "exec-1", status: "prepared" },
          agent_run: { agent_run_id: "run-1", status: "running", model: "claude-sonnet-5" },
        }),
      "/api/executions/recent": NO_RECENT_EXECUTIONS,
    });

    render(<TaskPlanner projects={PROJECTS} />);

    fireEvent.change(screen.getByLabelText("Describe el cambio"), {
      target: { value: "Añadir la pantalla de seguimiento de ejecuciones." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generar plan" }));

    await waitFor(() => expect(screen.getByText("Plan generado")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Aprobar y ejecutar con Claude" }));

    await waitFor(() =>
      expect(screen.getByText("Seguimiento de la ejecución")).toBeInTheDocument(),
    );
    await waitFor(() => expect(screen.getByText("Ejecutando agente")).toBeInTheDocument());

    // Conserva el identificador de la ejecución activa en la URL y en localStorage.
    expect(window.location.search).toContain("execution=exec-1");
    expect(window.localStorage.getItem("cmg-ai-factory:active-execution-id")).toBe("exec-1");
  });

  it("retoma el seguimiento de la ejecución activa al recargar la página", async () => {
    window.localStorage.setItem("cmg-ai-factory:active-execution-id", "exec-9");

    mockRoutedFetch({
      "/api/execute/status": () =>
        jsonResponse({
          execution_id: "exec-9",
          phase: "completed",
          agent_run_id: "run-9",
          agent_run_status: "succeeded",
          started_at: "2026-07-20T10:00:00Z",
          finished_at: "2026-07-20T10:05:00Z",
          duration_ms: 300000,
          exit_code: 0,
          changes: null,
          pull_request: null,
          error: null,
          warnings: [],
          model: "claude-sonnet-5",
        }),
      "/api/executions/recent": NO_RECENT_EXECUTIONS,
    });

    render(<TaskPlanner projects={PROJECTS} />);

    await waitFor(() =>
      expect(screen.getByText("Seguimiento de la ejecución")).toBeInTheDocument(),
    );
    await waitFor(() =>
      expect(global.fetch).toHaveBeenCalledWith("/api/execute/status?execution_id=exec-9"),
    );
  });

  it("desactiva 'Ejecutar' mientras la ejecución activa siga en curso", async () => {
    mockRoutedFetch({
      "/api/plan": () => jsonResponse(buildPlan()),
      "/api/execute/status": () =>
        jsonResponse({
          execution_id: "exec-1",
          phase: "running_agent",
          agent_run_id: "run-1",
          agent_run_status: "running",
          started_at: "2026-07-20T10:00:00Z",
          finished_at: null,
          duration_ms: null,
          exit_code: null,
          changes: null,
          pull_request: null,
          error: null,
          warnings: [],
          model: "claude-sonnet-5",
        }),
      "/api/execute": () =>
        jsonResponse({
          execution: { execution_id: "exec-1", status: "prepared" },
          agent_run: { agent_run_id: "run-1", status: "running", model: "claude-sonnet-5" },
        }),
      "/api/executions/recent": NO_RECENT_EXECUTIONS,
    });

    render(<TaskPlanner projects={PROJECTS} />);

    fireEvent.change(screen.getByLabelText("Describe el cambio"), {
      target: { value: "Añadir la pantalla de seguimiento de ejecuciones." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generar plan" }));

    await waitFor(() => expect(screen.getByText("Plan generado")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Aprobar y ejecutar con Claude" }));

    const button = await screen.findByRole("button", { name: "Ya hay una ejecución en curso..." });
    expect(button).toBeDisabled();
  });
});
