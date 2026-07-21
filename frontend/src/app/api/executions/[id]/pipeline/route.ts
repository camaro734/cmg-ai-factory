import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Pipeline } from "@/types/api";

/**
 * Estado y fases del pipeline del ciclo de vida completo de una ejecución
 * (ADR 0014), pensado para sondearse cada pocos segundos desde la interfaz.
 *
 * Reenvía tal cual `GET /api/v1/executions/{id}/pipeline`. El backend ya redacta
 * su respuesta: nunca lleva la descripción, el prompt, el diff ni rutas
 * absolutas. Un 404 significa que esa ejecución todavía no tiene pipeline.
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;

  try {
    const pipeline: Pipeline = await api.getPipeline(id);
    return NextResponse.json(pipeline);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido consultar el pipeline." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido consultar el pipeline." },
      { status: 500 },
    );
  }
}
