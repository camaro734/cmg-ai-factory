import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { DeliveryDecision } from "@/types/api";

/** Aprobación de un clic (ADR 0017): fusiona el Pull Request y, si es la fábrica,
 * encadena el autodespliegue. Solo administración (lo exige el backend). */
export async function POST(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    const decision: DeliveryDecision = await api.approveDelivery(id);
    return NextResponse.json(decision);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido aprobar la entrega." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido aprobar la entrega." }, { status: 500 });
  }
}
