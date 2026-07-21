import type { PipelinePhaseName } from "@/types/api";

/**
 * El "equipo" de la fábrica: los roles declarados en `agents/<rol>/agent.yaml`
 * (ADR 0013). Es un catálogo cerrado y estable, así que se refleja aquí como
 * dato en lugar de exponer un endpoint nuevo. `provider`/`model` son los que
 * declara cada `agent.yaml`; `phase` es la fase del pipeline en la que participa
 * el rol (ADR 0014), o `null` si actúa fuera del pipeline (el CTO planifica).
 */
export interface TeamRole {
  role: string;
  name: string;
  title: string;
  provider: string;
  model: string;
  description: string;
  /** Si escribe código (solo el developer; QA solo toca pruebas). */
  writesCode: boolean;
  /** Fase del pipeline en la que participa, o `null` si actúa en la planificación. */
  phase: PipelinePhaseName | null;
}

export const TEAM_ROSTER: readonly TeamRole[] = [
  {
    role: "cto",
    name: "CTO",
    title: "Planificación",
    provider: "anthropic",
    model: "claude-opus-4-8",
    description:
      "Descompone la petición en tareas, identifica el proyecto afectado y decide alcance y prioridades. No escribe código.",
    writesCode: false,
    phase: null,
  },
  {
    role: "developer",
    name: "Developer",
    title: "Implementación",
    provider: "anthropic",
    model: "claude-sonnet-5",
    description:
      "Implementa el cambio dentro de un workspace Git aislado. Es el único agente que escribe código, a través del Claude Code Adapter.",
    writesCode: true,
    phase: "developer",
  },
  {
    role: "security",
    name: "Seguridad",
    title: "Revisión de seguridad",
    provider: "anthropic",
    model: "claude-opus-4-8",
    description:
      "Revisa el diff en busca de secretos, accesos a producción, comandos destructivos y fugas. Puede vetar: un veto es vinculante.",
    writesCode: false,
    phase: "security",
  },
  {
    role: "qa",
    name: "QA",
    title: "Pruebas y cobertura",
    provider: "anthropic",
    model: "claude-sonnet-5",
    description:
      "Escribe y ajusta las pruebas del proyecto y vigila la cobertura. Solo toca ficheros de pruebas.",
    writesCode: false,
    phase: "qa",
  },
  {
    role: "reviewer",
    name: "Revisor",
    title: "Informe final",
    provider: "anthropic",
    model: "claude-opus-4-8",
    description:
      "Recibe el diff y el resultado de las verificaciones y redacta el informe markdown para reports/ y la ejecución. No escribe código.",
    writesCode: false,
    phase: "reviewer",
  },
] as const;

/** Un rol con su participación reciente en pipelines (número de pipelines
 * recientes en los que su fase llegó a ejecutarse). `null` si no se pudo
 * calcular (p. ej. sin permiso para leer ejecuciones). */
export interface TeamRoleWithParticipation extends TeamRole {
  pipelines_participated: number | null;
}

export interface TeamResponse {
  roles: TeamRoleWithParticipation[];
  /** Pipelines recientes inspeccionados para el cálculo de participación. */
  total_pipelines: number;
  /** `false` si no se pudo consultar la participación (los roles salen igual). */
  participation_available: boolean;
}
