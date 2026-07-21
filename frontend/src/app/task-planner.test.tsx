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
    await waitFor(() => expect(screen.getByText("Ejecutando el agente")).toBeInTheDocument());

    // Conserva el identificador de la ejecución activa en la URL y en localStorage.
    expect(window.location.search).toContain("execution=exec-1");
    expect(window.localStorage.getItem("cmg-ai-factory:active-execution-id")).toBe("exec-1");
  });

  it("lanza el pipeline completo reenviando la descripción original y muestra su vista", async () => {
    mockRoutedFetch({
      "/api/plan": () => jsonResponse(buildPlan()),
      // Debe ir antes que "/api/execute" para no ser interceptada por el prefijo.
      "/api/execute/pipeline": () =>
        jsonResponse({ execution_id: "exec-2", pipeline: { execution_id: "exec-2" } }),
      "/api/executions/exec-2/pipeline": () =>
        jsonResponse({
          execution_id: "exec-2",
          project_key: "demo",
          branch: "ai/task/exec-2",
          status: "running",
          phases: [
            {
              name: "developer",
              status: "running",
              detail: null,
              started_at: "2026-07-20T10:00:00Z",
              finished_at: null,
            },
          ],
          started_at: "2026-07-20T10:00:00Z",
          updated_at: "2026-07-20T10:00:00Z",
          finished_at: null,
          requested_by: "carlos@cmghidraulica.com",
          failure_reason: null,
          developer_agent_run_id: null,
          security: null,
          verifications: [],
          changes: null,
          report: null,
          pull_request: null,
          warnings: [],
        }),
      "/api/executions/recent": NO_RECENT_EXECUTIONS,
    });

    render(<TaskPlanner projects={PROJECTS} />);

    fireEvent.change(screen.getByLabelText("Describe el cambio"), {
      target: { value: "Añadir la pantalla de seguimiento de ejecuciones." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generar plan" }));

    await waitFor(() => expect(screen.getByText("Plan generado")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Ejecutar con pipeline completo" }));

    await waitFor(() =>
      expect(screen.getByText("Pipeline del ciclo de vida")).toBeInTheDocument(),
    );

    // La descripción original viaja en el cuerpo, sin volver a pedirla.
    const calls = (global.fetch as ReturnType<typeof vi.fn>).mock.calls as unknown as Array<
      [string, { body: string } | undefined]
    >;
    const launch = calls.find(([url]) => url === "/api/execute/pipeline");
    expect(launch).toBeDefined();
    const body = JSON.parse(launch![1]!.body);
    expect(body.description).toBe("Añadir la pantalla de seguimiento de ejecuciones.");
    expect(body.plan_fingerprint).toBe("fp-1");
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
});
