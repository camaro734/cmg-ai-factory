import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { DeployRun } from "@/types/api";

/** Estado y fases de un autodespliegue (ADR 0017), para sondearlo desde la UI. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    const deploy: DeployRun = await api.getDeploy(id);
    return NextResponse.json(deploy);
  } catch (caught) {
    if (caught instanceof ApiError) {
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido consultar el despliegue." },
        { status: caught.status },
      );
    }
    return NextResponse.json({ error: "No se ha podido consultar el despliegue." }, { status: 500 });
  }
}
