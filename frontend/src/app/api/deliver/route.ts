import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Delivery } from "@/types/api";

/**
 * Fase de entrega posterior al agente: commit, push y Pull Request.
 *
 * Todo ocurre en el servidor: el navegador nunca ve la API key ni el token de
 * GitHub, ni habla con el backend directamente. Aquí solo se reenvía el
 * `execution_id` a la ruta protegida del backend.
 *
 * Las barreras de seguridad de verdad las pone el backend: exige que exista una
 * ejecución de agente que terminara bien y dejara cambios, aplica el gating de
 * aprobación humana para riesgo medium/high, nunca hace push a la rama principal
 * y nunca fusiona el Pull Request. Aquí no se replica esa lógica: solo se
 * transmite el resultado.
 */
export async function POST(request: Request) {
  let body: { execution_id?: string };

  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  const executionId = body.execution_id?.trim();
  if (!executionId) {
    return NextResponse.json(
      { error: "Falta la ejecución que entregar." },
      { status: 400 },
    );
  }

  try {
    const delivery: Delivery = await api.deliverExecution(executionId);
    return NextResponse.json(delivery);
  } catch (caught) {
    if (caught instanceof ApiError) {
      // El backend redacta sus mensajes de error: es seguro reenviarlos.
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido entregar la ejecución." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido entregar la ejecución." },
      { status: 500 },
    );
  }
}
