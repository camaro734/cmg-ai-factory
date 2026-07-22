import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";

/** Rechazo con motivo (ADR 0017): cierra el Pull Request con el motivo como
 * comentario y marca la ejecución rechazada. Solo administración. */
export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let reason = "";
  try {
    const body = (await request.json()) as { reason?: string };
    reason = body.reason?.trim() ?? "";
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }
  if (!reason) {
    return NextResponse.json({ error: "El rechazo exige un motivo." }, { status: 400 });
  }
  try {
    const execution = await api.rejectDelivery(id, reason);
    return NextResponse.json(execution);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido rechazar la entrega." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido rechazar la entrega." }, { status: 500 });
  }
}
