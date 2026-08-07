import Link from "next/link";
import { api } from "@/lib/api/client";
import type { Project, ScaffoldedProject } from "@/types/api";

export default async function ProjectsPage() {
  let projects: Project[] = [];
  let error: string | null = null;
  try {
    projects = (await api.listProjects()).projects;
  } catch {
    error = "No se han podido cargar los proyectos.";
  }

  let isAdmin = false;
  try {
    isAdmin = (await api.me()).role === "admin";
  } catch {
    isAdmin = false;
  }

  let scaffoldedProjects: ScaffoldedProject[] = [];
  try {
    scaffoldedProjects = (await api.listProjectCreations()).projects;
  } catch {
    scaffoldedProjects = [];
  }

  const ICONS: Record<string, string> = {
    factory: "🏭",
    erp: "📡",
    telemetry: "🔧",
  };

  const ICON_CLASSES: Record<string, string> = {
    factory: "sf-card-icon--factory",
    erp: "sf-card-icon--monitor",
    telemetry: "sf-card-icon--pipe",
  };

  return (
    <div className="sf-page">
      {/* Cabecera */}
      <div className="sf-page-header">
        <div>
          <h1 className="sf-page-title">Proyectos del catálogo</h1>
          <p className="sf-page-subtitle">
            Ruta:{" "}
            <code className="sf-code">/factory/projects</code>
            {!error && ` · ${projects.length} proyectos registrados`}
          </p>
        </div>
        {isAdmin && (
          <Link href="/factory/projects/new" className="sf-btn-sm">
            + Nuevo proyecto
          </Link>
        )}
      </div>

      {error && (
        <div className="alert alert--error" role="alert">
          {error}
        </div>
      )}

      {/* Grid de tarjetas */}
      {!error && (
        <div className="sf-cards-grid">
          {projects.map((project) => (
            <article key={project.key} className="sf-project-card">
              <div className="sf-card-header">
                <div className={`sf-card-icon ${ICON_CLASSES[project.key] ?? "sf-card-icon--factory"}`}>
                  {ICONS[project.key] ?? "📦"}
                </div>
                <div>
                  <div className="sf-card-title">{project.name}</div>
                  <div className="sf-card-desc">
                    {project.key} · {project.uses_docker ? "Docker" : "Sin Docker"}
                  </div>
                </div>
              </div>

              {/* Stack */}
              {(project.languages.length > 0 || project.frameworks.length > 0) && (
                <div>
                  <div className="sf-stack-label">Stack</div>
                  <div className="sf-stack-row">
                    {project.languages.map((lang) => (
                      <span key={lang} className="sf-stack-pill sf-stack-pill--lang">
                        {lang}
                      </span>
                    ))}
                    {project.frameworks.map((fw) => (
                      <span key={fw} className="sf-stack-pill sf-stack-pill--frame">
                        {fw}
                      </span>
                    ))}
                    {project.uses_docker && (
                      <span className="sf-stack-pill sf-stack-pill--tool">Docker</span>
                    )}
                  </div>
                </div>
              )}

              {/* Capacidades */}
              {project.capabilities.length > 0 && (
                <div>
                  <div className="sf-stack-label">Capacidades</div>
                  <div className="sf-caps-row">
                    {project.capabilities.map((cap) => (
                      <span key={cap} className="sf-cap-pill">
                        {cap}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* Footer */}
              <div className="sf-card-footer">
                <Link href={`/factory/${project.key}/logs`} className="sf-btn-sm">
                  Abrir →
                </Link>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Creados desde la fábrica: pendientes de incorporar al catálogo
          versionado (config/projects.yaml, ADR 0006) mediante el flujo de
          revisión habitual. */}
      {scaffoldedProjects.length > 0 && (
        <div>
          <h2 className="sf-page-title" style={{ fontSize: 16, marginBottom: 12 }}>
            Creados desde la fábrica
          </h2>
          <div className="sf-cards-grid">
            {scaffoldedProjects.map((project) => (
              <article key={project.creation_id} className="sf-project-card">
                <div className="sf-card-header">
                  <div className="sf-card-icon" style={{ background: "linear-gradient(135deg, #f2efe8, #c8d0e0)" }}>
                    🧱
                  </div>
                  <div>
                    <div className="sf-card-title">{project.name}</div>
                    <div className="sf-card-desc">
                      {project.slug} ·{" "}
                      {project.status === "repository_created"
                        ? "Repositorio creado"
                        : "Scaffold generado"}
                    </div>
                  </div>
                </div>

                {project.description && <p className="sf-card-desc">{project.description}</p>}

                {project.capabilities.length > 0 && (
                  <div>
                    <div className="sf-stack-label">Capacidades</div>
                    <div className="sf-caps-row">
                      {project.capabilities.map((cap) => (
                        <span key={cap} className="sf-cap-pill">
                          {cap}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                <div className="sf-card-footer" style={{ justifyContent: "flex-start" }}>
                  <span className="sf-badge-neutral">Pendiente de incorporar al catálogo</span>
                </div>
              </article>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
