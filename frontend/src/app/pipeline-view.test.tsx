import { act } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PipelineView } from "./pipeline-view";
import type { Pipeline, PipelinePhase, PipelinePhaseName, PipelinePhaseStatus } from "@/types/api";

const PHASE_ORDER: PipelinePhaseName[] = [
  "prepare_workspace",
  "preflight",
  "developer",
  "security",
  "verifications",
  "qa",
  "reviewer",
  "delivery",
];

function phase(
  name: PipelinePhaseName,
  status: PipelinePhaseStatus,
  overrides: Partial<PipelinePhase> = {},
): PipelinePhase {
  return {
    name,
    status,
    detail: null,
    started_at: "2026-07-20T10:00:00Z",
    finished_at: "2026-07-20T10:00:05Z",
    ...overrides,
  };
}

function buildPipeline(overrides: Partial<Pipeline> = {}): Pipeline {
  return {
    execution_id: "exec-1",
    project_key: "demo",
    branch: "ai/task/exec-1",
    status: "awaiting_approval",
    phases: PHASE_ORDER.map((name) => phase(name, "succeeded")),
    started_at: "2026-07-20T10:00:00Z",
    updated_at: "2026-07-20T10:05:00Z",
    finished_at: "2026-07-20T10:05:00Z",
    requested_by: "carlos@cmghidraulica.com",
    failure_reason: null,
    developer_agent_run_id: "run-1",
    security: { decision: "approve", findings: [] },
    verifications: [{ name: "test", status: "succeeded", exit_code: 0 }],
    changes: null,
    report: { path: "reports/exec-1.md", markdown: "# Informe\n\n- Todo correcto" },
    pull_request: {
      number: 5,
      url: "https://github.com/example/repo/pull/5",
      title: "Cambio propuesto",
      branch: "ai/task/exec-1",
    },
    warnings: [],
    ...overrides,
  };
}

function jsonResponse(body: unknown, ok = true) {
  return Promise.resolve({ ok, json: async () => body });
}

describe("PipelineView", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = vi.fn();
  });

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("dibuja la línea de fases con sus etiquetas y el estado global", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildPipeline()));

    render(<PipelineView executionId="exec-1" />);

    await waitFor(() => expect(screen.getByText("Developer")).toBeInTheDocument());
    expect(screen.getByText("Seguridad")).toBeInTheDocument();
    expect(screen.getByText("Verificaciones")).toBeInTheDocument();
    expect(screen.getByText("Revisor")).toBeInTheDocument();
    expect(screen.getByText("Entrega")).toBeInTheDocument();
    expect(screen.getByText("Esperando aprobación")).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith("/api/executions/exec-1/pipeline");
  });

  it("sondea el pipeline y se detiene al llegar a un estado terminal", async () => {
    vi.useFakeTimers();
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock
      .mockReturnValueOnce(jsonResponse(buildPipeline({ status: "running", finished_at: null })))
      .mockReturnValueOnce(jsonResponse(buildPipeline({ status: "awaiting_approval" })));

    render(<PipelineView executionId="exec-1" />);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);

    // Estado terminal: ya no se sondea más aunque pase el tiempo.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("muestra los hallazgos de seguridad con su tipo al expandir la fase", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(
      jsonResponse(
        buildPipeline({
          status: "security_vetoed",
          phases: PHASE_ORDER.map((name) =>
            name === "security" ? phase(name, "vetoed") : phase(name, "succeeded"),
          ),
          security: {
            decision: "veto",
            findings: [{ kind: "secret_exposed", detail: "Se encontró una clave en el diff." }],
          },
        }),
      ),
    );

    render(<PipelineView executionId="exec-1" />);

    await waitFor(() =>
      expect(screen.getByText("Se encontró una clave en el diff.")).toBeInTheDocument(),
    );
    expect(screen.getByText("secret_exposed")).toBeInTheDocument();
    expect(screen.getByText("Veto (vinculante)")).toBeInTheDocument();
  });

  it("renderiza el informe del revisor y el enlace al Pull Request", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildPipeline()));

    render(<PipelineView executionId="exec-1" />);

    // El markdown del informe se renderiza (título y punto de lista), no en crudo.
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Informe" })).toBeInTheDocument(),
    );
    expect(screen.getByText("Todo correcto")).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Cambio propuesto" });
    expect(link).toHaveAttribute("href", "https://github.com/example/repo/pull/5");
  });

  it("muestra el motivo cuando el pipeline falla", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(
      jsonResponse(
        buildPipeline({
          status: "failed",
          failure_reason: "El developer superó el tiempo máximo.",
          pull_request: null,
        }),
      ),
    );

    render(<PipelineView executionId="exec-1" />);

    await waitFor(() =>
      expect(screen.getByText("El developer superó el tiempo máximo.")).toBeInTheDocument(),
    );
  });
});
