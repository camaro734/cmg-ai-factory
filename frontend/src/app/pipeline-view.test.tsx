import { act } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PipelineView } from "./pipeline-view";
import type {
  Pipeline,
  PipelinePhase,
  PipelinePhaseName,
  PipelinePhaseStatus,
  RepairRound,
} from "@/types/api";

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

const REPAIR_PHASE_ORDER: PipelinePhaseName[] = ["developer", "security", "verifications", "qa"];

function repairRound(attempt: number, qaStatus: PipelinePhaseStatus): RepairRound {
  return {
    attempt,
    phases: REPAIR_PHASE_ORDER.map((name) =>
      phase(name, name === "qa" ? qaStatus : "succeeded"),
    ),
    developer_agent_run_id: `run-repair-${attempt}`,
    security: { decision: "approve", findings: [] },
    verifications: [
      { name: "typecheck", status: qaStatus === "succeeded" ? "succeeded" : "failed", exit_code: null },
    ],
    changes: null,
  };
}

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
    repairs: [],
    resolved_attempt: 0,
    budget_usd: 5,
    design: null,
    research: null,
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
    // Aparece al menos una vez; en awaiting_approval, el panel de aprobación lo
    // muestra en primer plano además de la fase del revisor (ADR 0017).
    await waitFor(() =>
      expect(screen.getAllByRole("heading", { name: "Informe" }).length).toBeGreaterThan(0),
    );
    expect(screen.getAllByText("Todo correcto").length).toBeGreaterThan(0);

    const link = screen.getByRole("link", { name: "Cambio propuesto" });
    expect(link).toHaveAttribute("href", "https://github.com/example/repo/pull/5");
  });

  it("ofrece aprobar y rechazar cuando espera aprobación y el usuario es admin", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildPipeline()));

    render(<PipelineView executionId="exec-1" isAdmin={true} />);

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Aprobar y publicar" })).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Rechazar con motivo" })).toBeInTheDocument();
  });

  it("un no-admin ve el informe pero no los botones de decisión", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildPipeline()));

    render(<PipelineView executionId="exec-1" isAdmin={false} />);

    await waitFor(() =>
      expect(screen.getByText(/Un administrador debe revisar/)).toBeInTheDocument(),
    );
    expect(
      screen.queryByRole("button", { name: "Aprobar y publicar" }),
    ).not.toBeInTheDocument();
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

  it("dibuja las rondas de corrección e indica en qué ronda se resolvió", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(
      jsonResponse(
        buildPipeline({
          status: "awaiting_approval",
          resolved_attempt: 2,
          budget_usd: 15,
          repairs: [repairRound(1, "failed"), repairRound(2, "succeeded")],
        }),
      ),
    );

    render(<PipelineView executionId="exec-1" />);

    await waitFor(() =>
      expect(screen.getByText("Rondas de corrección (2)")).toBeInTheDocument(),
    );
    expect(screen.getByText("Corrección 1/2")).toBeInTheDocument();
    expect(screen.getByText("Corrección 2/2")).toBeInTheDocument();
    expect(screen.getByText("Resuelto en la corrección 2/2.")).toBeInTheDocument();
    // El coste acumulado se muestra.
    expect(screen.getByText("$15.00")).toBeInTheDocument();
  });

  it("ofrece reintentar como ejecución nueva cuando el pipeline falla", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(
      jsonResponse(
        buildPipeline({
          status: "failed",
          resolved_attempt: null,
          failure_reason: "Agotadas las 2 rondas de corrección.",
          repairs: [repairRound(1, "failed"), repairRound(2, "failed")],
          pull_request: null,
        }),
      ),
    );

    const onRetryAsNew = vi.fn();
    render(<PipelineView executionId="exec-1" onRetryAsNew={onRetryAsNew} />);

    const button = await screen.findByRole("button", {
      name: "Reintentar como ejecución nueva",
    });
    fireEvent.click(button);
    expect(onRetryAsNew).toHaveBeenCalledTimes(1);
  });

  it("no ofrece reintentar cuando el pipeline terminó bien", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(buildPipeline()));

    render(<PipelineView executionId="exec-1" onRetryAsNew={vi.fn()} />);

    await waitFor(() => expect(screen.getByText("Developer")).toBeInTheDocument());
    expect(
      screen.queryByRole("button", { name: "Reintentar como ejecución nueva" }),
    ).not.toBeInTheDocument();
  });

  const DESIGN_CONTEXT = {
    description: "Rediseña la pantalla",
    planFingerprint: "fp-1",
    projectHint: "demo",
  };

  function designPipeline(): Pipeline {
    return buildPipeline({
      status: "awaiting_design_approval",
      finished_at: null,
      phases: PHASE_ORDER.map((name) =>
        phase(name, name === "prepare_workspace" || name === "preflight" ? "succeeded" : "pending"),
      ),
      report: null,
      pull_request: null,
      design: {
        status: "awaiting_approval",
        approved_round: null,
        started_at: "2026-07-20T10:00:00Z",
        finished_at: null,
        rounds: [
          {
            round: 1,
            mockup_html: "<!doctype html><html><body><h1>Mockup</h1></body></html>",
            notes: "Jerarquía clara.",
            feedback: null,
            created_at: "2026-07-20T10:00:03Z",
          },
        ],
      },
    });
  }

  it("muestra el mockup en un iframe sandbox y los botones de diseño para un admin", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(designPipeline()));

    render(
      <PipelineView executionId="exec-1" isAdmin designPlanContext={DESIGN_CONTEXT} />,
    );

    const frame = (await screen.findByTitle("Mockup del diseño")) as HTMLIFrameElement;
    // Aislamiento estricto: sandbox vacío (sin scripts) y el HTML por srcDoc.
    expect(frame.getAttribute("sandbox")).toBe("");
    expect(frame.getAttribute("srcdoc")).toContain("<h1>Mockup</h1>");
    expect(screen.getByRole("button", { name: "Aprobar diseño" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saltar diseño" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pedir cambios" })).toBeInTheDocument();
  });

  it("aprobar el diseño llama al endpoint de aprobación", async () => {
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock.mockImplementation((url: string, options?: { method?: string }) => {
      if (options?.method === "POST") {
        return jsonResponse(buildPipeline({ status: "running", finished_at: null }));
      }
      return jsonResponse(designPipeline());
    });

    render(
      <PipelineView executionId="exec-1" isAdmin designPlanContext={DESIGN_CONTEXT} />,
    );

    const button = await screen.findByRole("button", { name: "Aprobar diseño" });
    await act(async () => {
      fireEvent.click(button);
    });

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/executions/exec-1/pipeline/design/approve",
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });

  it("sin contexto del plan, un admin no puede aprobar el diseño desde aquí", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(designPipeline()));

    render(<PipelineView executionId="exec-1" isAdmin designPlanContext={null} />);

    await screen.findByTitle("Mockup del diseño");
    expect(
      screen.queryByRole("button", { name: "Aprobar diseño" }),
    ).not.toBeInTheDocument();
  });

  // --- Fase de investigación previa (ADR 0020) -------------------------------

  function researchPipeline(): Pipeline {
    return buildPipeline({
      status: "awaiting_research_approval",
      finished_at: null,
      phases: PHASE_ORDER.map((name) =>
        phase(name, name === "prepare_workspace" || name === "preflight" ? "succeeded" : "pending"),
      ),
      report: null,
      pull_request: null,
      research: {
        status: "awaiting_approval",
        approved_round: null,
        started_at: "2026-07-20T10:00:00Z",
        finished_at: null,
        rounds: [
          {
            round: 1,
            report: {
              findings: [
                {
                  claim: "La librería X soporta streaming",
                  relevance: "Evita cargar el fichero entero",
                  source_url: "https://example.org/docs",
                },
              ],
              recommendations: ["Usar la librería X"],
              risks: ["El API cambió en la v2"],
              discarded: [{ reference: "Blog sin fecha", reason: "fuente no primaria" }],
              used_web_search: true,
              queries_used: 2,
              limitations: null,
            },
            feedback: null,
            created_at: "2026-07-20T10:00:03Z",
          },
        ],
      },
    });
  }

  it("muestra el informe con sus fuentes enlazadas y los botones para un admin", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(researchPipeline()));

    render(
      <PipelineView executionId="exec-1" isAdmin designPlanContext={DESIGN_CONTEXT} />,
    );

    expect(await screen.findByText("La librería X soporta streaming")).toBeInTheDocument();
    // La fuente del hallazgo es un enlace real que se abre sin referer.
    const source = screen.getByRole("link", { name: "https://example.org/docs" });
    expect(source.getAttribute("href")).toBe("https://example.org/docs");
    expect(source.getAttribute("rel")).toContain("noreferrer");
    expect(screen.getByText("Usar la librería X")).toBeInTheDocument();
    expect(screen.getByText("Búsquedas web ejecutadas: 2.")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Aprobar investigación" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pedir más" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Saltar" })).toBeInTheDocument();
  });

  it("aprobar la investigación llama a su endpoint", async () => {
    const fetchMock = global.fetch as ReturnType<typeof vi.fn>;
    fetchMock.mockImplementation((url: string, options?: { method?: string }) => {
      if (options?.method === "POST") {
        return jsonResponse(buildPipeline({ status: "running", finished_at: null }));
      }
      return jsonResponse(researchPipeline());
    });

    render(
      <PipelineView executionId="exec-1" isAdmin designPlanContext={DESIGN_CONTEXT} />,
    );

    const button = await screen.findByRole("button", { name: "Aprobar investigación" });
    await act(async () => {
      fireEvent.click(button);
    });

    const postCall = fetchMock.mock.calls.find(
      ([, options]) => (options as { method?: string } | undefined)?.method === "POST",
    );
    expect(postCall?.[0]).toBe("/api/executions/exec-1/pipeline/research/approve");
  });

  it("un no-admin ve el informe pero no puede decidir sobre la investigación", async () => {
    (global.fetch as ReturnType<typeof vi.fn>).mockReturnValue(jsonResponse(researchPipeline()));

    render(<PipelineView executionId="exec-1" designPlanContext={DESIGN_CONTEXT} />);

    expect(await screen.findByText("La librería X soporta streaming")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Aprobar investigación" }),
    ).not.toBeInTheDocument();
  });
});
