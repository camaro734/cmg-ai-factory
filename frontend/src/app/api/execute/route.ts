import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { ExecuteResult } from "@/types/api";

/**
 * Flujo "aprobar y ejecutar con Claude" para planes de riesgo bajo.
 *
 * Todo ocurre en el servidor: el navegador nunca ve la API key ni habla con el
 * backend directamente. Se encadena crear ejecución → preparar workspace →
 * lanzar Claude en segundo plano, y solo si el plan es realmente de riesgo
 * bajo.
 *
 * El agente se lanza por la ruta asíncrona (`.../agents/claude/start`): esta
 * petición responde en cuanto el registro nace en `running`, sin esperar a que
 * el agente termine. El seguimiento del desenlace lo hace la interfaz
 * sondeando `GET /api/execute/status`.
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
    confirmed?: boolean;
    confirmation_phrase?: string;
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

  // Los planes bloqueados siguen sin poder ejecutarse. Los riesgos medium/high
  // requieren aprobación explícita a través del endpoint protegido del backend.
  if (body.risk === "blocked") {
    return NextResponse.json(
      {
        error:
          "Este plan está clasificado como bloqueado y no puede ejecutarse desde la interfaz.",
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

    let approvedExecution = execution;

    if (
      execution.requires_human_approval &&
      execution.status === "pending_approval" &&
      (execution.risk === "medium" || execution.risk === "high")
    ) {
      approvedExecution = await api.approveExecution(
        execution.execution_id,
        {
          confirmed: body.confirmed === true,
          confirmation_phrase: body.confirmation_phrase?.trim() ?? "",
        },
      );
    }

    if (approvedExecution.status !== "ready") {
      return NextResponse.json(
        {
          error:
            "La ejecución no ha quedado preparada para continuar después de la aprobación.",
        },
        { status: 409 },
      );
    }

    const prepared = await api.prepareExecution(approvedExecution.execution_id);

    const agentRun = await api.startClaudeAgent(prepared.execution_id, {
      // Identificador único de este intento: evita relanzar por reintentos.
      agent_run_request_id: crypto.randomUUID(),
      description,
      project_hint: projectHint,
      plan_fingerprint: planFingerprint,
    });

    const result: ExecuteResult = { execution: prepared, agent_run: agentRun };
    return NextResponse.json(result, { status: 202 });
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
