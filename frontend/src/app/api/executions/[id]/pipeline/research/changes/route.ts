import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Pipeline } from "@/types/api";

/** Pide más: el investigador amplía el informe y el pipeline se vuelve a pausar
 * (ADR 0020). Reenvía el texto libre además de la descripción y la huella.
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
      { error: "Falta información del plan para pedir más investigación." },
      { status: 400 },
    );
  }
  if (!feedback) {
    return NextResponse.json(
      { error: "Describe qué quieres ampliar o aclarar del informe." },
      { status: 400 },
    );
  }
  try {
    const pipeline: Pipeline = await api.requestMoreResearch(id, {
      description,
      project_hint: body.project_hint?.trim() ?? null,
      plan_fingerprint: planFingerprint,
      feedback,
    });
    return NextResponse.json(pipeline, { status: 202 });
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido pedir más investigación." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido pedir más investigación." },
      { status: 500 },
    );
  }
}
