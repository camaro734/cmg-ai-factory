import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { ExecutionListResponse } from "@/types/api";

const RECENT_LIMIT = 10;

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

    const result: ExecutionListResponse = { executions: recent };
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
