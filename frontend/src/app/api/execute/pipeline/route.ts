import { NextResponse } from "next/server";

import { ApiError, api } from "@/lib/api/client";
import type { Pipeline } from "@/types/api";

/** Resultado del lanzamiento "ejecutar con pipeline completo". */
interface ExecutePipelineResult {
  execution_id: string;
  pipeline: Pipeline;
}

/**
 * Flujo "ejecutar con pipeline completo" (ADR 0014), la vía "empresa" del
 * planificador. A diferencia de `/api/execute` (que lanza solo al developer),
 * encadena crear ejecución → aprobar → preparar → **lanzar el pipeline
 * completo** en segundo plano, y termina devolviendo el registro del pipeline
 * en `running`. El desenlace se sigue sondeando
 * `GET /api/executions/{id}/pipeline`.
 *
 * La descripción viaja desde el planificador (el cliente la conserva): el
 * backend no confía en ella, recalcula el plan y exige que la huella coincida
 * con la de la ejecución. Todo ocurre en el servidor: el navegador nunca ve la
 * API key ni habla con el backend directamente.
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
    unblocked?: boolean;
    unblock_justification?: string;
    visual?: boolean | null;
    research?: boolean | null;
    auto_publish?: boolean;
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

  // Los planes bloqueados no pueden ejecutarse por ninguna vía.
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
      // Desbloqueo por administrador (ADR 0016): el backend exige permiso y
      // justificación; si no llega marcado, es una ejecución normal.
      unblocked: body.unblocked === true,
      unblock_justification: body.unblock_justification,
      // Tarea visual (ADR 0019): preferencia del usuario; el servidor recalcula
      // el valor autoritativo y lo persiste en la ejecución.
      visual: body.visual ?? null,
      // Investigación previa (ADR 0020): misma semántica que `visual`.
      research: body.research ?? null,
      // Publicación automática (ADR 0022): decisión explícita del creador; el
      // backend exige el permiso de entrega.
      auto_publish: body.auto_publish === true,
    });

    let approvedExecution = execution;

    if (
      execution.requires_human_approval &&
      execution.status === "pending_approval" &&
      (execution.risk === "medium" || execution.risk === "high")
    ) {
      approvedExecution = await api.approveExecution(execution.execution_id, {
        confirmed: body.confirmed === true,
        confirmation_phrase: body.confirmation_phrase?.trim() ?? "",
      });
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

    const pipeline = await api.startPipeline(prepared.execution_id, {
      description,
      project_hint: projectHint,
      plan_fingerprint: planFingerprint,
    });

    const result: ExecutePipelineResult = {
      execution_id: prepared.execution_id,
      pipeline,
    };
    return NextResponse.json(result, { status: 202 });
  } catch (caught) {
    if (caught instanceof ApiError) {
      // El backend redacta sus mensajes de error: es seguro reenviarlos.
      return NextResponse.json(
        { error: caught.detail ?? "No se ha podido lanzar el pipeline." },
        { status: caught.status },
      );
    }
    return NextResponse.json(
      { error: "No se ha podido lanzar el pipeline." },
      { status: 500 },
    );
  }
}
