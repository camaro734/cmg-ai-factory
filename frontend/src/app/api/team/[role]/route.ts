import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { TeamRoleModel, UpdateTeamMemberRequest } from "@/types/api";

/**
 * Reasigna proveedor y modelo de un rol (administración, ADR 0018). Reenvía al
 * backend, que impone las reglas duras (developer con proveedor fijo, proveedor
 * activo con credencial) y audita el cambio. La ruta no decide nada: solo
 * transporta y traduce los errores del backend a un cuerpo `{ error }`.
 */
export async function PUT(
  request: Request,
  { params }: { params: Promise<{ role: string }> },
) {
  const { role } = await params;

  let body: Partial<UpdateTeamMemberRequest>;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  if (typeof body.provider !== "string" || typeof body.model !== "string") {
    return NextResponse.json(
      { error: "Faltan el proveedor o el modelo." },
      { status: 400 },
    );
  }

  const payload: UpdateTeamMemberRequest = { provider: body.provider, model: body.model };

  try {
    const updated: TeamRoleModel = await api.updateTeamMember(role, payload);
    return NextResponse.json(updated);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido reasignar el rol." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido reasignar el rol." },
      { status: 500 },
    );
  }
}
