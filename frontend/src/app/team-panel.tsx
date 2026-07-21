"use client";

import { useEffect, useState } from "react";

import { TEAM_ROSTER, type TeamResponse, type TeamRoleWithParticipation } from "@/lib/team";

/** Estado inicial: el catálogo estático sin participación, para que el panel
 * pinte de inmediato aunque la consulta de participación aún no haya vuelto. */
const INITIAL_ROLES: TeamRoleWithParticipation[] = TEAM_ROSTER.map((role) => ({
  ...role,
  pipelines_participated: null,
}));

function initials(name: string): string {
  return name.slice(0, 2).toUpperCase();
}

function providerLabel(provider: string): string {
  return provider.charAt(0).toUpperCase() + provider.slice(1);
}

/**
 * Panel "Equipo": los roles de la fábrica (agents/*, ADR 0013) con su proveedor
 * y modelo, y su participación reciente en pipelines (ADR 0014). El catálogo se
 * pinta al instante; la participación llega tras consultar `/api/team`.
 */
export function TeamPanel() {
  const [roles, setRoles] = useState<TeamRoleWithParticipation[]>(INITIAL_ROLES);
  const [totalPipelines, setTotalPipelines] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const response = await fetch("/api/team");
        if (!response.ok) {
          return;
        }
        const result = (await response.json()) as TeamResponse;
        if (!cancelled) {
          setRoles(result.roles);
          setTotalPipelines(result.participation_available ? result.total_pipelines : null);
        }
      } catch {
        // El catálogo ya está pintado; la participación es un extra opcional.
      }
    }

    load();

    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section className="panel" aria-labelledby="team-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="team-heading">Equipo</h2>
          <p className="panel__subtitle">
            Los roles de agentes de la fábrica, su modelo y su actividad reciente.
          </p>
        </div>
        <span className="badge badge--accent">
          {roles.length} {roles.length === 1 ? "rol" : "roles"}
        </span>
      </div>

      <div className="team-grid">
        {roles.map((role) => (
          <article className="team-card" key={role.role}>
            <div className="team-card__top">
              <span
                className={
                  role.writesCode ? "team-card__avatar team-card__avatar--writes" : "team-card__avatar"
                }
                aria-hidden="true"
              >
                {initials(role.name)}
              </span>
              <div>
                <div className="team-card__role">{role.name}</div>
                <div className="team-card__title">{role.title}</div>
              </div>
            </div>

            <p className="team-card__desc">{role.description}</p>

            <div className="team-card__model">
              <span className="team-card__chip">{providerLabel(role.provider)}</span>
              <span className="team-card__chip">{role.model}</span>
            </div>

            <div className="team-card__participation">
              {role.phase === null ? (
                "Actúa en la planificación, fuera del pipeline."
              ) : role.pipelines_participated === null ? (
                "Participación reciente no disponible."
              ) : totalPipelines && totalPipelines > 0 ? (
                <>
                  Participó en <strong>{role.pipelines_participated}</strong> de {totalPipelines}{" "}
                  pipelines recientes.
                </>
              ) : (
                "Aún sin pipelines recientes."
              )}
            </div>
          </article>
        ))}
      </div>
    </section>
  );
}
