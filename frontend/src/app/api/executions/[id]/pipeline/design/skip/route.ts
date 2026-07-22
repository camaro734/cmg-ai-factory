import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Pipeline } from "@/types/api";

/** Salta el diseño y reanuda el pipeline sin mockup (ADR 0019). Responde 202. */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let body: { description?: string; project_hint?: string; plan_fingerprint?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }
  const description = body.description?.trim();
  const planFingerprint = body.plan_fingerprint?.trim();
  if (!description || !planFingerprint) {
    return NextResponse.json(
      { error: "Falta información del plan para saltar el diseño." },
      { status: 400 },
    );
  }
  try {
    const pipeline: Pipeline = await api.skipDesign(id, {
      description,
      project_hint: body.project_hint?.trim() ?? null,
      plan_fingerprint: planFingerprint,
    });
    return NextResponse.json(pipeline, { status: 202 });
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido saltar el diseño." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido saltar el diseño." }, { status: 500 });
  }
}
