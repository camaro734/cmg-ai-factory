import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { AIProvider } from "@/types/api";

/**
 * Guarda o rota la credencial de un proveedor de IA (administración).
 *
 * El secreto viaja del navegador a esta ruta y de aquí al backend, siempre en
 * el servidor: el backend lo cifra en su cofre y NUNCA lo devuelve. La respuesta
 * es el estado del proveedor (metadatos, incluida la pista), sin la clave.
 */
export async function PUT(
  request: Request,
  { params }: { params: Promise<{ providerId: string }> },
) {
  const { providerId } = await params;

  let body: { secret?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  if (typeof body.secret !== "string" || body.secret.trim().length === 0) {
    return NextResponse.json({ error: "La credencial no puede estar vacía." }, { status: 400 });
  }

  try {
    const settings: AIProvider = await api.setAIProviderCredential(providerId, {
      secret: body.secret,
    });
    return NextResponse.json(settings);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido guardar la credencial." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido guardar la credencial." },
      { status: 500 },
    );
  }
}

/**
 * Retira la credencial guardada. Idempotente en el backend (borrar lo que no
 * existe no falla). Al quedarse sin credencial, el proveedor se desactiva.
 */
export async function DELETE(
  _request: Request,
  { params }: { params: Promise<{ providerId: string }> },
) {
  const { providerId } = await params;

  try {
    const settings: AIProvider = await api.removeAIProviderCredential(providerId);
    return NextResponse.json(settings);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido retirar la credencial." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido retirar la credencial." },
      { status: 500 },
    );
  }
}
