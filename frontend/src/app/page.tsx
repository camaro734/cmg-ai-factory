import { TaskPlanner } from "@/app/task-planner";
import { api } from "@/lib/api/client";
import type { Project } from "@/types/api";

export default async function Home() {
  let projects: Project[] = [];
  let error: string | null = null;

  try {
    projects = (await api.listProjects()).projects;
  } catch {
    error = "No se ha podido contactar con el backend.";
  }

  return (
    <div className="page-shell">
      <header className="app-header">
        <div className="app-header__inner">
          <span className="app-header__logo" aria-hidden="true">
            CMG
          </span>
          <div>
            <h1 className="app-header__title">CMG AI Factory</h1>
            <p className="app-header__subtitle">
              Plataforma de ingeniería asistida por IA de CMG Hidráulica.
            </p>
          </div>
        </div>
      </header>

      <main className="page-content">
        {error ? (
          <div className="alert alert--error" role="alert">
            {error}
          </div>
        ) : (
          <>
            <section className="panel">
              <div className="panel__header">
                <h2>Proyectos gestionados</h2>
                <span className="badge badge--neutral">
                  {projects.length} {projects.length === 1 ? "proyecto" : "proyectos"}
                </span>
              </div>

              <div className="project-grid">
                {projects.map((project) => (
                  <article className="project-card" key={project.key}>
                    <div className="project-card__header">
                      <h3>{project.name}</h3>
                      <span className="project-card__key">{project.key}</span>
                    </div>

                    {project.languages.length || project.frameworks.length ? (
                      <div className="project-card__tags">
                        {[...project.languages, ...project.frameworks].map((tag) => (
                          <span className="badge badge--neutral" key={tag}>
                            {tag}
                          </span>
                        ))}
                        {project.uses_docker ? (
                          <span className="badge badge--neutral">Docker</span>
                        ) : null}
                      </div>
                    ) : (
                      <p className="project-card__empty">Sin metadatos adicionales.</p>
                    )}
                  </article>
                ))}
              </div>
            </section>

            <TaskPlanner projects={projects} />
          </>
        )}
      </main>
    </div>
  );
}
