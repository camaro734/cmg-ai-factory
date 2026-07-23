import Link from "next/link";
import { api } from "@/lib/api/client";
import type { Project } from "@/types/api";

export default async function ProjectsPage() {
  let projects: Project[] = [];
  let error: string | null = null;
  try {
    projects = (await api.listProjects()).projects;
  } catch {
    error = "No se han podido cargar los proyectos.";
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
    </div>
  );
}
