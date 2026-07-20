import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { AIProvider } from "@/types/api";

/**
 * Prueba de conexión de un proveedor de IA (administración).
 *
 * No acepta cuerpo: la credencial usada es siempre la que ya está guardada en
 * el cofre del backend, nunca una que llegue desde el navegador.
 */
export async function POST(
  _request: Request,
  { params }: { params: Promise<{ providerId: string }> },
) {
  const { providerId } = await params;

  try {
    const settings: AIProvider = await api.testAIProviderConnection(providerId);
    return NextResponse.json(settings);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido probar la conexión." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido probar la conexión." },
      { status: 500 },
    );
  }
}
