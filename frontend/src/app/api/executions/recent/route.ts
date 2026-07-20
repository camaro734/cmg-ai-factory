import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Execution, RecentExecutionListResponse, RecentExecutionSummary } from "@/types/api";

const RECENT_LIMIT = 10;

/**
 * Añade a una ejecución su fase agregada (`run-status`) y el modelo de su
 * agente más reciente, para la tabla de "Ejecuciones recientes". Reutiliza
 * los mismos endpoints de solo lectura que ya usa el seguimiento individual
 * (`GET /api/execute/status`); no hay ninguna ruta nueva en el backend.
 *
 * Si la consulta adicional falla para una ejecución, esa fila simplemente se
 * queda sin fase/duración/modelo: no se rompe la lista entera por un dato de
 * más.
 */
async function withRunStatus(execution: Execution): Promise<RecentExecutionSummary> {
  try {
    const runStatus = await api.getExecutionRunStatus(execution.execution_id);

    let model: string | null = null;
    if (runStatus.agent_run_id) {
      try {
        model = (await api.getAgentRun(runStatus.agent_run_id)).model;
      } catch {
        model = null;
      }
    }

    return {
      ...execution,
      phase: runStatus.phase,
      duration_ms: runStatus.duration_ms,
      model,
      pull_request: runStatus.pull_request,
    };
  } catch {
    return { ...execution, phase: null, duration_ms: null, model: null, pull_request: null };
  }
}

/**
 * "Ejecuciones recientes": las últimas ejecuciones registradas, para poder
 * reabrir su seguimiento sin recordar el identificador. Reutiliza la lista de
 * ejecuciones que ya existe (`GET /api/v1/executions`); no hay ninguna ruta
 * nueva en el backend.
 */
export async function GET() {
  try {
    const { executions } = await api.listExecutions();

    const recent = [...executions]
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
      .slice(0, RECENT_LIMIT);

    const enriched = await Promise.all(recent.map(withRunStatus));

    const result: RecentExecutionListResponse = { executions: enriched };
    return NextResponse.json(result);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se han podido cargar las ejecuciones recientes." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se han podido cargar las ejecuciones recientes." },
      { status: 500 },
    );
  }
}
