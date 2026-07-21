import { NextResponse } from "next/server";

import { api } from "@/lib/api/client";
import { TEAM_ROSTER, type TeamResponse } from "@/lib/team";
import type { Pipeline } from "@/types/api";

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
 * Panel "Equipo": el catálogo de roles (estático, de `agents/<rol>/agent.yaml`) más
 * su participación reciente en pipelines. No hay endpoint de "listar pipelines"
 * en el backend, así que se toman las últimas ejecuciones y se consulta el
 * pipeline de cada una (un 404 significa que esa ejecución no tuvo pipeline y se
 * ignora). Si no se pueden leer las ejecuciones, los roles se devuelven igual
 * con participación desconocida: el panel sigue siendo útil.
 */
export async function GET() {
  let pipelines: Pipeline[] = [];
  let participationAvailable = true;

  try {
    const { executions } = await api.listExecutions();
    const recent = [...executions]
      .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
      .slice(0, RECENT_LIMIT);

    const results = await Promise.all(
      recent.map((execution) =>
        api.getPipeline(execution.execution_id).catch(() => null),
      ),
    );
    pipelines = results.filter((item): item is Pipeline => item !== null);
  } catch {
    participationAvailable = false;
  }

  const response: TeamResponse = {
    roles: TEAM_ROSTER.map((role) => ({
      ...role,
      pipelines_participated: !participationAvailable
        ? null
        : role.phase === null
          ? null
          : pipelines.filter((pipeline) => phaseRan(pipeline, role.phase as string)).length,
    })),
    total_pipelines: pipelines.length,
    participation_available: participationAvailable,
  };

  return NextResponse.json(response);
}
