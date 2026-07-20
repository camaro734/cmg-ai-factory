import { act } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RecentExecutions } from "./recent-executions";
import type { RecentExecutionSummary } from "@/types/api";

function buildExecution(overrides: Partial<RecentExecutionSummary> = {}): RecentExecutionSummary {
  return {
    execution_id: "exec-123456789012",
    work_request_id: "wr-1",
    project_key: "demo",
    agent: "backend",
    risk: "low",
    requires_human_approval: false,
    status: "prepared",
    branch: "ai/task/f1525405-9f07-477a-b467-cf5ca473-88656ecd7b54",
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
    phase: "running_agent",
    duration_ms: 12000,
    model: "claude-sonnet-5",
    pull_request: null,
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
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

  it("carga las últimas ejecuciones disponibles y las muestra en la tabla", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      jsonResponse({
        executions: [
          buildExecution({ execution_id: "exec-1", project_key: "demo" }),
          buildExecution({ execution_id: "exec-2", project_key: "otro-proyecto" }),
        ],
      }),
    );

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("2 ejecuciones")).toBeInTheDocument());
    expect(screen.getByText("demo")).toBeInTheDocument();
    expect(screen.getByText("otro-proyecto")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/executions/recent");
  });

  it("trunca el identificador de ejecución y la rama, mostrando el valor completo en el título", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      jsonResponse({
        executions: [
          buildExecution({
            execution_id: "exec--seguimiento-de-ejecuciones--0123456789ab",
            branch: "ai/task/f1525405-9f07-477a-b467-cf5ca473-88656ecd7b54",
          }),
        ],
      }),
    );

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("1 ejecución")).toBeInTheDocument());

    const idCell = screen.getByTitle("exec--seguimiento-de-ejecuciones--0123456789ab");
    expect(idCell.textContent).not.toBe("exec--seguimiento-de-ejecuciones--0123456789ab");
    expect(idCell.textContent).toContain("…");

    const branchCell = screen.getByTitle("ai/task/f1525405-9f07-477a-b467-cf5ca473-88656ecd7b54");
    expect(branchCell.textContent).not.toBe("ai/task/f1525405-9f07-477a-b467-cf5ca473-88656ecd7b54");
    expect(branchCell.textContent).toContain("…");
  });

  it("permite abrir una ejecución reciente para consultar su estado", async () => {
    const onOpen = vi.fn();
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValue(
      jsonResponse({ executions: [buildExecution({ execution_id: "exec-7" })] }),
    );

    render(<RecentExecutions onOpen={onOpen} />);

    const button = await screen.findByRole("button", { name: "Ver seguimiento" });
    fireEvent.click(button);

    expect(onOpen).toHaveBeenCalledWith("exec-7");
  });

  it("muestra 'Ver PR' solo cuando la ejecución tiene un Pull Request", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      jsonResponse({
        executions: [
          buildExecution({
            execution_id: "exec-with-pr",
            phase: "completed",
            pull_request: {
              number: 5,
              url: "https://github.com/example/repo/pull/5",
              title: "Mejorar el seguimiento",
              branch: "ai/task/exec-with-pr",
            },
          }),
        ],
      }),
    );

    render(<RecentExecutions onOpen={vi.fn()} />);

    const link = await screen.findByRole("link", { name: "Ver PR" });
    expect(link).toHaveAttribute("href", "https://github.com/example/repo/pull/5");
  });

  it("muestra un mensaje cuando no hay ninguna ejecución registrada", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      jsonResponse({ executions: [] }),
    );

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() =>
      expect(
        screen.getByText("Todavía no hay ninguna ejecución registrada."),
      ).toBeInTheDocument(),
    );
  });

  it("muestra un error cuando falla la carga", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockResolvedValueOnce(
      jsonResponse({ error: "No se ha podido contactar con el backend." }, false),
    );

    render(<RecentExecutions onOpen={vi.fn()} />);

    await waitFor(() =>
      expect(screen.getByText("No se ha podido contactar con el backend.")).toBeInTheDocument(),
    );
  });

  it("se refresca cada cinco segundos mientras haya una ejecución activa, y se detiene al terminar", async () => {
    vi.useFakeTimers();
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock
      .mockReturnValueOnce(
        jsonResponse({ executions: [buildExecution({ phase: "running_agent" })] }),
      )
      .mockReturnValueOnce(
        jsonResponse({ executions: [buildExecution({ phase: "completed" })] }),
      );

    render(<RecentExecutions onOpen={vi.fn()} />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Ya no quedan ejecuciones activas: se deja de sondear.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
