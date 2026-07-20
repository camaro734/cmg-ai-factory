import { act } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExecutionTracker } from "./execution-tracker";
import type { TrackedRunStatus } from "@/types/api";

function buildStatus(overrides: Partial<TrackedRunStatus> = {}): TrackedRunStatus {
  return {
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
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

describe("ExecutionTracker", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("consulta el estado inmediatamente al montar y muestra fase, modelo y código de salida", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValueOnce(
      jsonResponse(
        buildStatus({
          phase: "running_agent",
          agent_run_status: "running",
          model: "claude-sonnet-5",
        }),
      ),
    );

    render(<ExecutionTracker executionId="exec-1" />);

    await waitFor(() => expect(screen.getByText("Ejecutando el agente")).toBeInTheDocument());
    expect(screen.getByText("En curso")).toBeInTheDocument();
    expect(screen.getByText("claude-sonnet-5")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/execute/status?execution_id=exec-1");
  });

  it("sondea el estado cada dos segundos y se detiene al terminar con éxito", async () => {
    vi.useFakeTimers();
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock
      .mockReturnValueOnce(jsonResponse(buildStatus({ phase: "running_agent" })))
      .mockReturnValueOnce(jsonResponse(buildStatus({ phase: "verifying" })))
      .mockReturnValueOnce(
        jsonResponse(
          buildStatus({
            phase: "completed",
            agent_run_status: "succeeded",
            finished_at: "2026-07-20T10:05:00Z",
            duration_ms: 300000,
            exit_code: 0,
            pull_request: {
              number: 42,
              url: "https://github.com/example/repo/pull/42",
              title: "Añadir seguimiento de ejecuciones",
              branch: "ai/task/exec-1",
            },
          }),
        ),
      );

    render(<ExecutionTracker executionId="exec-1" />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
    // "Completado" aparece dos veces: la fase y el estado del agente.
    expect(screen.getAllByText("Completado")).toHaveLength(2);

    // Fase terminal: ya no se sondea más aunque pase el tiempo.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("muestra el enlace al Pull Request cuando la entrega terminó bien", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValueOnce(
      jsonResponse(
        buildStatus({
          phase: "completed",
          agent_run_status: "succeeded",
          pull_request: {
            number: 7,
            url: "https://github.com/example/repo/pull/7",
            title: "Conectar la interfaz con el backend",
            branch: "ai/task/exec-1",
          },
        }),
      ),
    );

    render(<ExecutionTracker executionId="exec-1" />);

    const link = await screen.findByRole("link", {
      name: "Conectar la interfaz con el backend",
    });
    expect(link).toHaveAttribute("href", "https://github.com/example/repo/pull/7");
  });

  it("detiene el sondeo y muestra el mensaje del backend cuando el agente falla", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValueOnce(
      jsonResponse(
        buildStatus({
          phase: "failed",
          agent_run_status: "failed",
          error: "El agente terminó con un error. Revisa la salida de la ejecución de agente.",
        }),
      ),
    );

    render(<ExecutionTracker executionId="exec-1" />);

    await waitFor(() =>
      expect(
        screen.getByText(
          "El agente terminó con un error. Revisa la salida de la ejecución de agente.",
        ),
      ).toBeInTheDocument(),
    );
    // El agente mismo falló: no hay entrega que reintentar.
    expect(screen.queryByRole("button", { name: "Reintentar entrega" })).not.toBeInTheDocument();
  });

  it("muestra 'Reintentar entrega' solo cuando el agente terminó bien y la entrega falló", async () => {
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock.mockReturnValueOnce(
      jsonResponse(
        buildStatus({
          phase: "failed",
          agent_run_status: "succeeded",
          error: "No se ha podido subir la rama al remoto.",
        }),
      ),
    );

    render(<ExecutionTracker executionId="exec-1" />);

    await waitFor(() =>
      expect(screen.getByText("No se ha podido subir la rama al remoto.")).toBeInTheDocument(),
    );

    const retryButton = screen.getByRole("button", { name: "Reintentar entrega" });

    fetchMock.mockReturnValueOnce(
      jsonResponse({
        execution_id: "exec-1",
        project_key: "demo",
        branch: "ai/task/exec-1",
        base_branch: "main",
        status: "succeeded",
        phases: [],
        commit_message: "chore: entrega",
        started_at: "2026-07-20T10:06:00Z",
        finished_at: "2026-07-20T10:06:05Z",
        pull_request: {
          number: 9,
          url: "https://github.com/example/repo/pull/9",
          title: "Entrega reintentada",
          branch: "ai/task/exec-1",
        },
        warnings: [],
      }),
    );
    fetchMock.mockReturnValueOnce(
      jsonResponse(
        buildStatus({
          phase: "completed",
          agent_run_status: "succeeded",
          pull_request: {
            number: 9,
            url: "https://github.com/example/repo/pull/9",
            title: "Entrega reintentada",
            branch: "ai/task/exec-1",
          },
        }),
      ),
    );

    fireEvent.click(retryButton);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/deliver",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await screen.findByRole("link", { name: "Entrega reintentada" });
  });
});
