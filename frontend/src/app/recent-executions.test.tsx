import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RecentExecutions } from "./recent-executions";
import type { Execution } from "@/types/api";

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

describe("RecentExecutions", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("carga las últimas ejecuciones disponibles y las muestra", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        executions: [
          buildExecution({ execution_id: "exec-1", project_key: "demo" }),
          buildExecution({ execution_id: "exec-2", project_key: "otro-proyecto" }),
        ],
      }),
    });

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("2 ejecuciones")).toBeInTheDocument());
    expect(screen.getByText("exec-1")).toBeInTheDocument();
    expect(screen.getByText("exec-2")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/executions/recent");
  });

  it("permite abrir una ejecución reciente para consultar su estado", async () => {
    const onOpen = vi.fn();
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: true,
      json: async () => ({ executions: [buildExecution({ execution_id: "exec-7" })] }),
    });

    render(<RecentExecutions onOpen={onOpen} />);

    const button = await screen.findByRole("button", { name: "Ver seguimiento" });
    fireEvent.click(button);

    expect(onOpen).toHaveBeenCalledWith("exec-7");
  });

  it("muestra un mensaje cuando no hay ninguna ejecución registrada", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: true,
      json: async () => ({ executions: [] }),
    });

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() =>
      expect(
        screen.getByText("Todavía no hay ninguna ejecución registrada."),
      ).toBeInTheDocument(),
    );
  });

  it("muestra un error cuando falla la carga", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce({
      ok: false,
      json: async () => ({ error: "No se ha podido contactar con el backend." }),
    });

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() =>
      expect(screen.getByText("No se ha podido contactar con el backend.")).toBeInTheDocument(),
    );
  });
});
