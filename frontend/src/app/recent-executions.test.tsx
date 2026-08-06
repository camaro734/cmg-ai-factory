import { act } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RecentExecutions } from "./recent-executions";
import type { Execution, RunStatus } from "@/types/api";

function buildExecution(overrides: Partial<Execution> = {}): Execution {
  return {
    execution_id: "exec-1",
    work_request_id: "wr-1",
    project_key: "demo",
    agent: "backend",
    risk: "low",
    requires_human_approval: false,
    status: "prepared",
    branch: "ai/task/exec-1",
    steps: [],
    step_count: 0,
    plan_fingerprint: "fp-1",
    description_digest: "digest-1",
    created_at: "2026-07-20T09:00:00Z",
    created_by: "carlos@cmghidraulica.com",
    updated_at: "2026-07-20T09:00:00Z",
    approved_at: null,
    approved_by: null,
    cancelled_at: null,
    cancelled_by: null,
    workspace_id: "ws-1",
    failure_reason: null,
    warnings: [],
    ...overrides,
  };
}

function buildRunStatus(overrides: Partial<RunStatus> = {}): RunStatus {
  return {
    execution_id: "exec-1",
    phase: "running_agent",
    agent_run_id: null,
    agent_run_status: null,
    started_at: "2026-07-20T09:00:00Z",
    finished_at: null,
    duration_ms: null,
    exit_code: null,
    changes: null,
    pull_request: null,
    error: null,
    warnings: [],
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

/** Enruta cada `fetch` según el prefijo de la URL: la lista de ejecuciones
 * recientes y el `run-status` de cada una viven en rutas distintas. */
function mockFetch(handlers: Record<string, () => Promise<unknown>>): typeof fetch {
  return vi.fn((input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    const found = Object.entries(handlers).find(([prefix]) => url.startsWith(prefix));
    if (!found) {
      throw new Error(`Fetch inesperado a ${url}`);
    }
    return found[1]();
  }) as unknown as typeof fetch;
}

describe("RecentExecutions", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("carga las últimas ejecuciones disponibles y las muestra", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({
          executions: [
            buildExecution({ execution_id: "exec-1", project_key: "demo" }),
            buildExecution({ execution_id: "exec-2", project_key: "otro-proyecto" }),
          ],
        }),
      "/api/executions/exec-1/run-status": () =>
        jsonResponse(buildRunStatus({ execution_id: "exec-1" })),
      "/api/executions/exec-2/run-status": () =>
        jsonResponse(buildRunStatus({ execution_id: "exec-2" })),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("2 ejecuciones")).toBeInTheDocument());
    expect(screen.getByText("exec-1")).toBeInTheDocument();
    expect(screen.getByText("exec-2")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/executions/recent");
  });

  it("consulta el estado real mediante run-status en vez de mostrar el estado bruto de la ejecución", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({
          executions: [buildExecution({ execution_id: "exec-1", status: "prepared" })],
        }),
      "/api/executions/exec-1/run-status": () =>
        jsonResponse(
          buildRunStatus({ execution_id: "exec-1", phase: "completed", duration_ms: 12_000 }),
        ),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("Completada")).toBeInTheDocument());
    expect(screen.queryByText("En curso")).not.toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/executions/exec-1/run-status");
  });

  it("actualiza el estado de las ejecuciones activas cada 5 segundos y deja de sondear al llegar a una fase terminal", async () => {
    vi.useFakeTimers();
    const runStatusMock = vi
      .fn()
      .mockReturnValueOnce(
        jsonResponse(buildRunStatus({ execution_id: "exec-1", phase: "running_agent" })),
      )
      .mockReturnValueOnce(
        jsonResponse(buildRunStatus({ execution_id: "exec-1", phase: "verifying" })),
      )
      .mockReturnValueOnce(
        jsonResponse(
          buildRunStatus({ execution_id: "exec-1", phase: "completed", duration_ms: 8_000 }),
        ),
      );

    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ executions: [buildExecution({ execution_id: "exec-1" })] }),
      "/api/executions/exec-1/run-status": () => runStatusMock(),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    // Deja que se resuelva la carga inicial de la lista y dispare el primer sondeo.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
      await vi.advanceTimersByTimeAsync(0);
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(runStatusMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(runStatusMock).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(runStatusMock).toHaveBeenCalledTimes(3);
    expect(screen.getByText("Completada")).toBeInTheDocument();

    // Fase terminal: ya no se sondea más aunque pase el tiempo.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(runStatusMock).toHaveBeenCalledTimes(3);
  });

  it("trunca visualmente el execution_id y la rama, y expone el valor completo en el título", async () => {
    const longId = "exec-01234567890123456789012345678901234567890123456789";
    const longBranch =
      "ai/task/una-rama-extremadamente-larga-pensada-para-comprobar-el-truncado-visual-de-la-tabla";

    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({
          executions: [buildExecution({ execution_id: longId, branch: longBranch })],
        }),
      [`/api/executions/${longId}/run-status`]: () =>
        jsonResponse(buildRunStatus({ execution_id: longId })),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    const idElement = await screen.findByTitle(longId);
    expect(idElement).toHaveClass("executions-table__id");

    const branchElement = screen.getByTitle(longBranch);
    expect(branchElement).toHaveClass("executions-table__branch");
  });

  it("muestra el enlace al Pull Request cuando el estado agregado lo incluye", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ executions: [buildExecution({ execution_id: "exec-9" })] }),
      "/api/executions/exec-9/run-status": () =>
        jsonResponse(
          buildRunStatus({
            execution_id: "exec-9",
            phase: "completed",
            pull_request: {
              number: 12,
              url: "https://github.com/example/repo/pull/12",
              title: "Corrige ejecuciones recientes",
              branch: "ai/task/exec-9",
            },
          }),
        ),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    const link = await screen.findByRole("link", { name: "Ver PR" });
    expect(link).toHaveAttribute("href", "https://github.com/example/repo/pull/12");
  });

  it("muestra la duración cuando el estado agregado la incluye", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ executions: [buildExecution({ execution_id: "exec-5" })] }),
      "/api/executions/exec-5/run-status": () =>
        jsonResponse(
          buildRunStatus({ execution_id: "exec-5", phase: "completed", duration_ms: 65_000 }),
        ),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await screen.findByText("1 min 5 s");
  });

  it("muestra un aviso de estado no disponible si falla la consulta de run-status, sin romper el resto de la lista", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({
          executions: [
            buildExecution({ execution_id: "exec-err" }),
            buildExecution({ execution_id: "exec-ok" }),
          ],
        }),
      "/api/executions/exec-err/run-status": () =>
        jsonResponse({ error: "No se ha podido consultar el estado." }, false),
      "/api/executions/exec-ok/run-status": () =>
        jsonResponse(buildRunStatus({ execution_id: "exec-ok", phase: "completed" })),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await screen.findByText("Estado no disponible");
    expect(screen.getByText("Completada")).toBeInTheDocument();
  });

  it("permite abrir una ejecución reciente para consultar su estado", async () => {
    const onOpen = vi.fn();
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ executions: [buildExecution({ execution_id: "exec-7" })] }),
      "/api/executions/exec-7/run-status": () =>
        jsonResponse(buildRunStatus({ execution_id: "exec-7" })),
    });

    render(<RecentExecutions onOpen={onOpen} onOpenPipeline={vi.fn()} />);

    const button = await screen.findByRole("button", { name: "Ver seguimiento" });
    fireEvent.click(button);

    expect(onOpen).toHaveBeenCalledWith("exec-7");
  });

  it("muestra un mensaje cuando no hay ninguna ejecución registrada", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () => jsonResponse({ executions: [] }),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await waitFor(() =>
      expect(
        screen.getByText("Todavía no hay ninguna ejecución registrada."),
      ).toBeInTheDocument(),
    );
  });

  it("muestra un error cuando falla la carga de la lista", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ error: "No se ha podido contactar con el backend." }, false),
    });

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={vi.fn()} />);

    await waitFor(() =>
      expect(screen.getByText("No se ha podido contactar con el backend.")).toBeInTheDocument(),
    );
  });
});

describe("aprobaciones pendientes", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("una ejecución esperando aprobación se distingue y ofrece revisar", async () => {
    global.fetch = mockFetch({
      "/api/executions/recent": () =>
        jsonResponse({ executions: [buildExecution({ execution_id: "exec-espera" })] }),
      "/api/executions/exec-espera/run-status": () =>
        jsonResponse(
          buildRunStatus({ execution_id: "exec-espera", phase: "awaiting_approval" }),
        ),
    });
    const onOpenPipeline = vi.fn();

    render(<RecentExecutions onOpen={vi.fn()} onOpenPipeline={onOpenPipeline} />);

    await waitFor(() =>
      expect(screen.getByText("Esperando tu aprobación")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Revisar y aprobar" }));
    expect(onOpenPipeline).toHaveBeenCalledWith("exec-espera");
  });
});
