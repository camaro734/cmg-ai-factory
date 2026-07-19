import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { ExecuteResult } from "@/types/api";

/**
 * Flujo "aprobar y ejecutar con Claude" para planes de riesgo bajo.
 *
 * Todo ocurre en el servidor: el navegador nunca ve la API key ni habla con el
 * backend directamente. Se encadena crear ejecución → preparar workspace →
 * lanzar Claude, y solo si el plan es realmente de riesgo bajo.
 *
 * La barrera de seguridad de verdad la pone el backend (recalcula el plan,
 * compara la huella y deja los planes que exigen aprobación humana en
 * `pending_approval`, sin poder prepararse). Aquí se replica la comprobación
 * como defensa en profundidad y para dar un mensaje claro.
 */
export async function POST(request: Request) {
  let body: {
    work_request_id?: string;
    description?: string;
    project_hint?: string;
    plan_fingerprint?: string;
    risk?: string;
  };

  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Petición no válida." }, { status: 400 });
  }

  const workRequestId = body.work_request_id?.trim();
  const description = body.description?.trim();
  const projectHint = body.project_hint?.trim();
  const planFingerprint = body.plan_fingerprint?.trim();

  if (!workRequestId || !description || !projectHint || !planFingerprint) {
    return NextResponse.json(
      { error: "Falta información del plan para poder ejecutarlo." },
      { status: 400 },
    );
  }

  // Comprobación temprana: nunca se ejecuta automáticamente un plan que no sea
  // de riesgo bajo. El backend lo vuelve a garantizar más abajo.
  if (body.risk && body.risk !== "low") {
    return NextResponse.json(
      {
        error:
          "Solo los planes de riesgo bajo se pueden ejecutar automáticamente. " +
          "Este plan requiere revisión y aprobación humana.",
      },
      { status: 409 },
    );
  }

  try {
    const execution = await api.createExecution({
      work_request_id: workRequestId,
      description,
      project_hint: projectHint,
      plan_fingerprint: planFingerprint,
    });

    // Un plan que exige aprobación humana nace en 'pending_approval' y no puede
    // prepararse. No lo forzamos: se detiene aquí con un mensaje explícito.
    if (execution.risk !== "low" || execution.requires_human_approval || execution.status !== "ready") {
      return NextResponse.json(
        {
          error:
            "El plan requiere aprobación humana previa y no puede ejecutarse " +
            "automáticamente. Un administrador debe aprobarlo primero.",
        },
        { status: 409 },
      );
    }

    const prepared = await api.prepareExecution(execution.execution_id);

    const agentRun = await api.runClaudeAgent(prepared.execution_id, {
      // Identificador único de este intento: evita relanzar por reintentos.
      agent_run_request_id: crypto.randomUUID(),
      description,
      project_hint: projectHint,
      plan_fingerprint: planFingerprint,
    });

    const result: ExecuteResult = { execution: prepared, agent_run: agentRun };
    return NextResponse.json(result);
  } catch (caught) {
    if (caught instanceof ApiError) {
      // El backend redacta sus mensajes de error: es seguro reenviarlos.
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido ejecutar el plan." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido ejecutar el plan." },
      { status: 500 },
    );
  }
}
