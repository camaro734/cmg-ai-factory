import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { AIProviderListResponse } from "@/types/api";

/**
 * Lista de Proveedores de IA (administración).
 *
 * Todo ocurre en el servidor: el navegador nunca ve la API key. El backend ya
 * exige `read:ai_providers`, así que una petición sin permisos suficientes
 * simplemente reenvía el 403 del backend.
 */
export async function GET() {
  try {
    const list: AIProviderListResponse = await api.listAIProviders();
    return NextResponse.json(list);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido consultar los proveedores de IA." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido consultar los proveedores de IA." },
      { status: 500 },
    );
  }
}
