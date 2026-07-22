import type { PipelinePhaseName, TeamRoleModel } from "@/types/api";

/**
 * Presentación del equipo (ADR 0018). El proveedor, el modelo y la descripción de
 * cada rol son ahora la **fuente única de verdad del backend** (`GET
 * /api/v1/team`, leído de `agents/<rol>/agent.yaml`). Aquí solo queda lo que el
 * backend no tiene: el **título** de la tarjeta, la **fase** del pipeline en la
 * que participa el rol (para el cálculo de participación, ADR 0014) y si **escribe
 * código** (para el estilo del avatar). Ningún proveedor/modelo se hornea aquí:
 * eso fue justo lo que divergió.
 */
export interface TeamPresentation {
  title: string;
  /** Fase del pipeline en la que participa, o `null` si actúa fuera (el CTO). */
  phase: PipelinePhaseName | null;
  writesCode: boolean;
}

export const TEAM_PRESENTATION: Record<string, TeamPresentation> = {
  cto: { title: "Planificación", phase: null, writesCode: false },
  // El Diseñador (ADR 0019) actúa antes del developer, en su fase de diseño, que
  // no forma parte de PIPELINE_PHASE_ORDER: por eso su `phase` es null.
  designer: { title: "Diseño de interfaz", phase: null, writesCode: false },
  developer: { title: "Implementación", phase: "developer", writesCode: true },
  security: { title: "Revisión de seguridad", phase: "security", writesCode: false },
  qa: { title: "Pruebas y cobertura", phase: "qa", writesCode: false },
  reviewer: { title: "Informe final", phase: "reviewer", writesCode: false },
};

const FALLBACK_PRESENTATION: TeamPresentation = { title: "", phase: null, writesCode: false };

export function presentationFor(role: string): TeamPresentation {
  return TEAM_PRESENTATION[role] ?? FALLBACK_PRESENTATION;
}

/** Un rol tal y como lo pinta el panel: el modelo real del backend más su
 * presentación y su participación reciente. */
export interface TeamRoleView extends TeamRoleModel {
  title: string;
  writesCode: boolean;
  phase: PipelinePhaseName | null;
  /** Nº de pipelines recientes en los que su fase llegó a ejecutarse, o `null`
   * si no se pudo calcular (o el rol actúa fuera del pipeline). */
  pipelines_participated: number | null;
}

export interface TeamResponse {
  roles: TeamRoleView[];
  total_pipelines: number;
  /** `false` si no se pudo consultar la participación (los roles salen igual). */
  participation_available: boolean;
}
