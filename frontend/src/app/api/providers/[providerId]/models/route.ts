import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { ProviderModelsResponse } from "@/types/api";

/**
 * Selector de modelos vivo (administración, ADR 0018). Reenvía al backend, que
 * consulta la API del proveedor con la credencial del cofre y degrada a
 * `available=false` si falla. Ante cualquier error de transporte, la ruta también
 * degrada a "no disponible" para que el selector caiga a texto libre en vez de
 * romperse.
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ providerId: string }> },
) {
  const { providerId } = await params;

  try {
    const models: ProviderModelsResponse = await api.listProviderModels(providerId);
    return NextResponse.json(models);
  } catch (caught) {
    if (caught instanceof ApiError && caught.status === 403) {
      return NextResponse.json({ error: caught.detail ?? "Sin permiso." }, { status: 403 });
    }
    const fallback: ProviderModelsResponse = { available: false, models: [] };
    return NextResponse.json(fallback);
  }
}
