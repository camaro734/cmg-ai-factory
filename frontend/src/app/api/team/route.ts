import { NextResponse } from "next/server";

import { api } from "@/lib/api/client";
import { presentationFor, type TeamResponse, type TeamRoleView } from "@/lib/team";
import type { Pipeline } from "@/types/api";

// El roster ya NO se hornea en el build: se lee del backend en cada petición
// (fuente única de verdad, ADR 0018). `force-dynamic` evita que Next lo cachee.
export const dynamic = "force-dynamic";

/** Cuántos pipelines recientes se inspeccionan para medir participación. */
const RECENT_LIMIT = 12;

/** Una fase "participó" si llegó a ejecutarse: ni pendiente ni omitida. */
function phaseRan(pipeline: Pipeline, phaseName: string): boolean {
  const phase = pipeline.phases.find((item) => item.name === phaseName);
  if (!phase) {
    return false;
  }
  return phase.status !== "pending" && phase.status !== "skipped";
}

/**
 * Panel "Equipo": el catálogo REAL de roles (backend, `GET /api/v1/team`, leído de
 * `agents/<rol>/agent.yaml`) enriquecido con su presentación (título, fase) y su
 * participación reciente en pipelines. La participación se calcula tomando las
 * últimas ejecuciones y consultando el pipeline de cada una (un 404 significa que
 * esa ejecución no tuvo pipeline y se ignora); si no se pueden leer, los roles
 * salen igual con participación desconocida.
 */
export async function GET() {
  let roleModels;
  try {
    roleModels = (await api.team()).roles;
  } catch {
    // Sin catálogo no hay panel útil: se devuelve vacío y el cliente lo indica.
    const empty: TeamResponse = {
      roles: [],
      total_pipelines: 0,
      participation_available: false,
    };
    return NextResponse.json(empty);
  }

  let pipelines: Pipeline[] = [];
  let participationAvailable = true;
  try {
    const { executions } = await api.listExecutions();
    const recent = [...executions]
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
      .slice(0, RECENT_LIMIT);

    const results = await Promise.all(
      recent.map((execution) => api.getPipeline(execution.execution_id).catch(() => null)),
    );
    pipelines = results.filter((item): item is Pipeline => item !== null);
  } catch {
    participationAvailable = false;
  }

  const roles: TeamRoleView[] = roleModels.map((model) => {
    const presentation = presentationFor(model.role);
    return {
      ...model,
      title: presentation.title,
      writesCode: presentation.writesCode,
      phase: presentation.phase,
      pipelines_participated:
        !participationAvailable || presentation.phase === null
          ? null
          : pipelines.filter((pipeline) => phaseRan(pipeline, presentation.phase as string)).length,
    };
  });

  const response: TeamResponse = {
    roles,
    total_pipelines: pipelines.length,
    participation_available: participationAvailable,
  };
  return NextResponse.json(response);
}
