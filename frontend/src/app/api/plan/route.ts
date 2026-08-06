import { NextResponse } from "next/server";

import { api } from "@/lib/api/client";

export async function POST(request: Request) {
  try {
    const body = (await request.json()) as {
      description?: string;
      project_hint?: string;
      visual?: boolean | null;
      research?: boolean | null;
    };

    const description = body.description?.trim();
    const projectHint = body.project_hint?.trim();

    if (!description || !projectHint) {
      return NextResponse.json(
        { error: "Debes indicar el proyecto y describir la tarea." },
        { status: 400 },
      );
    }

    const plan = await api.createPlan({
      description,
      project_hint: projectHint,
      // Toggle "Tarea visual" (ADR 0019): null/omitido deja decidir a la heurística.
      visual: body.visual ?? null,
      // Toggle "Investigar antes" (ADR 0020): misma semántica que `visual`.
      research: body.research ?? null,
    });

    return NextResponse.json(plan);
  } catch {
    return NextResponse.json(
      { error: "No se ha podido generar el plan." },
      { status: 500 },
    );
  }
}
