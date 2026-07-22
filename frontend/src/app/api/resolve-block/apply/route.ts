import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { AppliedResolution, ResolutionOption } from "@/types/api";

/**
 * Aplica la opción de resolución elegida (ADR 0016). Devuelve el plan ejecutable
 * (o ninguno, si se mantiene el bloqueo). Reservado a administración en el
 * backend; el error se propaga con su código.
 */
export async function POST(request: Request) {
  let body: {
    description?: string;
    project_hint?: string;
    option?: ResolutionOption;
    options_offered?: string[];
  };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  const description = body.description?.trim();
  if (!description || !body.option) {
    return NextResponse.json(
      { error: "Falta la descripción o la opción elegida." },
      { status: 400 },
    );
  }

  try {
    const result: AppliedResolution = await api.applyResolution({
      description,
      project_hint: body.project_hint?.trim(),
      option: body.option,
      options_offered: (body.options_offered ?? []) as ResolutionOption["type"][],
    });
    return NextResponse.json(result);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido aplicar la resolución." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido aplicar la resolución." }, { status: 500 });
  }
}
