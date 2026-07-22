import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Pipeline } from "@/types/api";

/** Pide cambios: el diseñador itera el mockup y el pipeline se vuelve a pausar
 * (ADR 0019). Reenvía el feedback libre además de la descripción y la huella.
 * Responde 202 con el registro en `running`. */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let body: {
    description?: string;
    project_hint?: string;
    plan_fingerprint?: string;
    feedback?: string;
  };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }
  const description = body.description?.trim();
  const planFingerprint = body.plan_fingerprint?.trim();
  const feedback = body.feedback?.trim();
  if (!description || !planFingerprint) {
    return NextResponse.json(
      { error: "Falta información del plan para pedir cambios." },
      { status: 400 },
    );
  }
  if (!feedback) {
    return NextResponse.json(
      { error: "Describe los cambios que quieres en el diseño." },
      { status: 400 },
    );
  }
  try {
    const pipeline: Pipeline = await api.requestDesignChanges(id, {
      description,
      project_hint: body.project_hint?.trim() ?? null,
      plan_fingerprint: planFingerprint,
      feedback,
    });
    return NextResponse.json(pipeline, { status: 202 });
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se han podido pedir cambios en el diseño." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se han podido pedir cambios en el diseño." },
      { status: 500 },
    );
  }
}
