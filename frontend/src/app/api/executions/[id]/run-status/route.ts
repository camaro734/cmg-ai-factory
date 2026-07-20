import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { RunStatus } from "@/types/api";

/**
 * Estado agregado de una ejecución, para "Ejecuciones recientes": a
 * diferencia de `/api/execute/status`, no completa el modelo del agente (esa
 * vista solo necesita la fase, la duración y el Pull Request).
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;

  try {
    const runStatus: RunStatus = await api.getExecutionRunStatus(id);
    return NextResponse.json(runStatus);
  } catch (caught) {
    if (caught instanceof ApiError) {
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
