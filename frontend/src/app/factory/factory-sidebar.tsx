"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Project, ScaffoldedProject } from "@/types/api";

interface FactorySidebarProps {
  projects: Project[];
  /** Proyectos creados desde la fábrica, pendientes de incorporar al catálogo
   * versionado (ver `docs/adr/0006-project-manager.md`). Se muestran aparte,
   * en el mismo selector, para que "crear" y "ver lo creado" queden juntos. */
  scaffoldedProjects?: ScaffoldedProject[];
  /** Solo administración crea proyectos nuevos (permiso `create:project`). */
  isAdmin?: boolean;
}

export function FactorySidebar({
  projects,
  scaffoldedProjects = [],
  isAdmin = false,
}: FactorySidebarProps) {
  const pathname = usePathname();

  const activeProject =
    projects.find((p) => pathname.includes(`/factory/${p.key}`)) ?? projects[0];

  const projectKey = activeProject?.key ?? "factory";

  function isActive(href: string) {
    return pathname === href || pathname.startsWith(href + "/");
  }

  function navClass(href: string) {
    return isActive(href) ? "sf-nav-item sf-nav-item--active" : "sf-nav-item";
  }

  return (
    <aside className="sf-sidebar">
      {/* Proyecto activo */}
      <div className="sf-project-header">
        <div className="sf-project-label">Proyecto activo</div>
        <div className="sf-project-name">
          <span className="sf-project-dot" />
          {activeProject?.name ?? projectKey}
        </div>
        <div className="sf-project-url">/factory/…</div>
      </div>

      {/* Sección principal */}
      <div className="sf-section">
        <div className="sf-section-label">Navegar</div>

        <Link href="/factory/projects" className={navClass("/factory/projects")}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <rect x="1" y="1" width="6" height="6" rx="1.5" />
            <rect x="9" y="1" width="6" height="6" rx="1.5" />
            <rect x="1" y="9" width="6" height="6" rx="1.5" />
            <rect x="9" y="9" width="6" height="6" rx="1.5" />
          </svg>
          Proyectos
        </Link>

        <Link href={`/factory/${projectKey}/pulls`} className={navClass(`/factory/${projectKey}/pulls`)}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <circle cx="4" cy="4" r="2" />
            <circle cx="4" cy="12" r="2" />
            <circle cx="12" cy="4" r="2" />
            <path d="M4 6v4M6 4h3a1 1 0 0 1 1 1v3" />
          </svg>
          Pull Requests
        </Link>

        <Link href={`/factory/${projectKey}/tests`} className={navClass(`/factory/${projectKey}/tests`)}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <path d="M6 2l-4 10h12L10 2H6z" />
            <path d="M7 6h2M8 6v3" />
          </svg>
          Tests
        </Link>

        <Link href={`/factory/${projectKey}/checks`} className={navClass(`/factory/${projectKey}/checks`)}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <path d="M3 5h10M3 8h7M3 11h5" />
            <circle cx="13" cy="11" r="2.5" />
            <path d="M12 11l.7.7 1.3-1.3" strokeLinecap="round" />
          </svg>
          Linter / Tipos
        </Link>

        <Link href={`/factory/${projectKey}/docker`} className={navClass(`/factory/${projectKey}/docker`)}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <rect x="1" y="7" width="14" height="7" rx="2" />
            <path d="M4 7V5M7 7V5M10 7V5" />
            <path d="M4 5H10" />
          </svg>
          Docker
        </Link>

        <Link href={`/factory/${projectKey}/logs`} className={navClass(`/factory/${projectKey}/logs`)}>
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <rect x="2" y="2" width="12" height="12" rx="2" />
            <path d="M5 6h6M5 9h4" />
          </svg>
          Logs
        </Link>
      </div>

      {/* Creación de proyectos nuevos desde cero */}
      {(isAdmin || scaffoldedProjects.length > 0) && (
        <div className="sf-section">
          <div className="sf-section-label">Creados desde la fábrica</div>

          {isAdmin && (
            <Link href="/factory/projects/new" className="sf-btn-new-project">
              <span className="sf-btn-new-project-plus">+</span>
              Nuevo proyecto
            </Link>
          )}

          {scaffoldedProjects.map((project) => (
            <span key={project.creation_id} className="sf-scaffolded-item" title={project.description}>
              <span className="sf-scaffolded-dot" />
              <span className="sf-scaffolded-info">
                <span className="sf-scaffolded-name">{project.name}</span>
                <span className="sf-scaffolded-status">
                  {project.status === "repository_created" ? "Repositorio creado" : "Scaffold generado"}
                </span>
              </span>
            </span>
          ))}
        </div>
      )}

      {/* Secciones próximamente */}
      <div className="sf-section">
        <div className="sf-section-label">En desarrollo</div>

        <span className="sf-nav-item sf-nav-item--soon">
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <circle cx="8" cy="8" r="6" />
            <path d="M8 5v3l2 2" />
          </svg>
          Historial
          <span className="sf-badge-soon">Pronto</span>
        </span>

        <span className="sf-nav-item sf-nav-item--soon">
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <path d="M8 2v4l3 1.5" />
            <circle cx="8" cy="8" r="6" />
          </svg>
          Métricas
          <span className="sf-badge-soon">Pronto</span>
        </span>

        <span className="sf-nav-item sf-nav-item--soon">
          <svg className="sf-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <path d="M2 12l4-4 3 3 5-7" />
          </svg>
          Cobertura
          <span className="sf-badge-soon">Pronto</span>
        </span>
      </div>

      {/* Footer */}
      <div className="sf-footer">
        <Link href="/" className="sf-footer-item">
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6">
            <path d="M6 12l4-4-4-4" />
          </svg>
          Volver al workspace
        </Link>
      </div>
    </aside>
  );
}
