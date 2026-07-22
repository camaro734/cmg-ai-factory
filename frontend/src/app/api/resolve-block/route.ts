import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { BlockResolution } from "@/types/api";

/**
 * Resolución asistida de un plan bloqueado (ADR 0016). Reenvía al backend, que
 * exige permiso de administración; el error se propaga con su código para que la
 * UI muestre 403 (no-admin) o 409 (no bloqueado) sin inventarse nada.
 */
export async function POST(request: Request) {
  let body: { description?: string; project_hint?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  const description = body.description?.trim();
  if (!description) {
    return NextResponse.json({ error: "Falta la descripción del plan bloqueado." }, { status: 400 });
  }

  try {
    const result: BlockResolution = await api.resolveBlock({
      description,
      project_hint: body.project_hint?.trim(),
    });
    return NextResponse.json(result);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido resolver el bloqueo." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido resolver el bloqueo." }, { status: 500 });
  }
}
