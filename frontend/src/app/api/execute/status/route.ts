import { NextRequest, NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { TrackedRunStatus } from "@/types/api";

/**
 * Estado agregado de una ejecución en segundo plano, pensado para sondearse
 * cada pocos segundos desde la interfaz.
 *
 * `run-status` no incluye el modelo del agente (no es de su incumbencia:
 * combina ejecución, agente y entrega). Si hay un `agent_run_id`, se completa
 * aquí con una segunda llamada de solo lectura, para que la interfaz no tenga
 * que hacerlo por su cuenta ni repetir la lógica de combinación.
 */
export async function GET(request: NextRequest) {
  const executionId = request.nextUrl.searchParams.get("execution_id")?.trim();

  if (!executionId) {
    return NextResponse.json(
      { error: "Falta la ejecución que consultar." },
      { status: 400 },
    );
  }

  try {
    const runStatus = await api.getExecutionRunStatus(executionId);

    let model: string | null = null;
    if (runStatus.agent_run_id) {
      try {
        const agentRun = await api.getAgentRun(runStatus.agent_run_id);
        model = agentRun.model;
      } catch {
        // El estado agregado sigue siendo válido sin el modelo: no se rompe
        // el seguimiento por un dato adicional que no se pudo completar.
        model = null;
      }
    }

    const result: TrackedRunStatus = { ...runStatus, model };
    return NextResponse.json(result);
  } catch (caught) {
    if (caught instanceof ApiError) {
      // El backend redacta sus mensajes de error: es seguro reenviarlos.
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido consultar el estado de la ejecución." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido consultar el estado de la ejecución." },
      { status: 500 },
    );
  }
}
