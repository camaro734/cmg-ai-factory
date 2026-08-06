"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { AIProvidersPanel } from "@/app/ai-providers-panel";
import { ExecutionTracker } from "@/app/execution-tracker";
import { PipelineView } from "@/app/pipeline-view";
import { RecentExecutions } from "@/app/recent-executions";
import { TaskPlanner } from "@/app/task-planner";
import { TeamPanel } from "@/app/team-panel";
import type { AIProvider, Project } from "@/types/api";

const BASE_TABS = [
  { id: "planner", label: "Vista general" },
  { id: "executions", label: "Ejecuciones" },
  { id: "team", label: "Equipo" },
] as const;

const ADMIN_TAB = { id: "admin", label: "Configuración" } as const;

type TabId = (typeof BASE_TABS)[number]["id"] | "admin";

const TOPBAR_TITLES: Record<TabId, string> = {
  planner: "Vista General del Workspace",
  executions: "Ejecuciones recientes",
  team: "Equipo de agentes",
  admin: "Configuración · Proveedores IA",
};

interface AppTabsProps {
  projects: Project[];
  isAdmin: boolean;
  aiProviders: AIProvider[];
  aiProvidersError: string | null;
  projectsError: string | null;
}

export function AppTabs({
  projects,
  isAdmin,
  aiProviders,
  aiProvidersError,
  projectsError,
}: AppTabsProps) {
  const searchParams = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();

  const rawTab = searchParams.get("tab") as TabId | null;
  const activeTab: TabId = rawTab ?? "planner";

  function navigate(tab: TabId) {
    const params = new URLSearchParams(searchParams.toString());
    params.set("tab", tab);
    router.replace(`${pathname}?${params.toString()}`);
  }

  function navClass(tab: TabId) {
    return activeTab === tab
      ? "sidebar-nav-item sidebar-nav-item--active"
      : "sidebar-nav-item";
  }

  return (
    <>
      {/* ── Sidebar ── */}
      <aside className="sidebar" aria-label="Navegación principal">
        <div className="sidebar-logo">
          <div className="logo-badge">
            <div className="logo-icon" aria-hidden="true">⚙</div>
            <div className="logo-text">
              <span className="logo-title">CMG Factory</span>
              <span className="logo-sub">AI Workspace</span>
            </div>
          </div>
        </div>

        <span className="sidebar-section-label">Workspace</span>

        <button
          type="button"
          className={navClass("planner")}
          onClick={() => navigate("planner")}
          aria-current={activeTab === "planner" ? "page" : undefined}
        >
          <span className="sidebar-nav-icon" aria-hidden="true">🏠</span>
          Vista general
        </button>

        <Link
          href="/factory/projects"
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">📦</span>
          Proyectos
          {projects.length > 0 && (
            <span className="sidebar-nav-badge">{projects.length}</span>
          )}
        </Link>

        <button
          type="button"
          className={navClass("executions")}
          onClick={() => navigate("executions")}
          aria-current={activeTab === "executions" ? "page" : undefined}
        >
          <span className="sidebar-nav-icon" aria-hidden="true">⚡</span>
          Ejecuciones
        </button>

        <Link
          href={`/factory/${projects[0]?.key ?? "factory"}/pulls`}
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">🔀</span>
          Pull Requests
        </Link>

        <button
          type="button"
          className={navClass("team")}
          onClick={() => navigate("team")}
          aria-current={activeTab === "team" ? "page" : undefined}
        >
          <span className="sidebar-nav-icon" aria-hidden="true">👥</span>
          Equipo
        </button>

        <span className="sidebar-section-label">Herramientas</span>

        <Link
          href={`/factory/${projects[0]?.key ?? "factory"}/tests`}
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">🧪</span>
          Tests
        </Link>
        <Link
          href={`/factory/${projects[0]?.key ?? "factory"}/checks`}
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">🔍</span>
          Linter / Tipos
        </Link>
        <Link
          href={`/factory/${projects[0]?.key ?? "factory"}/docker`}
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">🐳</span>
          Docker
        </Link>
        <Link
          href={`/factory/${projects[0]?.key ?? "factory"}/logs`}
          className="sidebar-nav-item"
        >
          <span className="sidebar-nav-icon" aria-hidden="true">📋</span>
          Logs
        </Link>

        <span className="sidebar-section-label">Sistema</span>

        {isAdmin ? (
          <button
            type="button"
            className={navClass("admin")}
            onClick={() => navigate("admin")}
            aria-current={activeTab === "admin" ? "page" : undefined}
          >
            <span className="sidebar-nav-icon" aria-hidden="true">⚙️</span>
            Configuración
          </button>
        ) : (
          <button type="button" className="sidebar-nav-item" disabled>
            <span className="sidebar-nav-icon" aria-hidden="true">⚙️</span>
            Configuración
          </button>
        )}

        <div className="sidebar-footer">
          <div className="sidebar-user-card">
            <div className="sidebar-avatar" aria-hidden="true">F</div>
            <div className="sidebar-user-info">
              <div className="sidebar-user-name">CMG AI Factory</div>
              <div className="sidebar-user-role">
                factory · {isAdmin ? "admin" : "usuario"}
              </div>
            </div>
          </div>
        </div>
      </aside>

      {/* ── Área principal ── */}
      <div className="app-main">
        <header className="topbar">
          <span className="topbar-title">{TOPBAR_TITLES[activeTab]}</span>
          <span className="topbar-chip">
            <span className="topbar-dot" aria-hidden="true" />
            Agente activo
          </span>
        </header>

        <main className="app-content" aria-label="Contenido principal">
          {activeTab === "planner" && (
            <div
              role="tabpanel"
              id="panel-planner"
              aria-label="Vista general"
              className="tab-panel"
            >
              {projectsError ? (
                <div className="alert alert--error" role="alert">
                  {projectsError}
                </div>
              ) : (
                <>
                  <WorkspaceHero projects={projects} />
                  <ProjectsSection projects={projects} />
                  <TaskPlanner projects={projects} isAdmin={isAdmin} />
                </>
              )}
            </div>
          )}

          {activeTab === "executions" && (
            <div
              role="tabpanel"
              id="panel-executions"
              aria-label="Ejecuciones"
              className="tab-panel"
            >
              <ExecutionsTab />
            </div>
          )}

          {activeTab === "team" && (
            <div
              role="tabpanel"
              id="panel-team"
              aria-label="Equipo"
              className="tab-panel"
            >
              <TeamPanel isAdmin={isAdmin} providers={aiProviders} />
            </div>
          )}

          {activeTab === "admin" && isAdmin && (
            <div
              role="tabpanel"
              id="panel-admin"
              aria-label="Configuración"
              className="tab-panel"
            >
              {aiProvidersError ? (
                <div className="alert alert--error" role="alert">
                  {aiProvidersError}
                </div>
              ) : (
                <AIProvidersPanel providers={aiProviders} />
              )}
            </div>
          )}
        </main>
      </div>
    </>
  );
}

/* ── Hero del workspace ── */

interface WorkspaceHeroProps {
  projects: Project[];
}

function WorkspaceHero({ projects }: WorkspaceHeroProps) {
  const first = projects[0];
  const languages = first?.languages ?? [];
  const frameworks = first?.frameworks ?? [];
  const usesDocker = first?.uses_docker ?? false;

  return (
    <div className="workspace-hero">
      <div className="workspace-hero__icon" aria-hidden="true">🏭</div>
      <div className="workspace-hero__info">
        <div className="workspace-hero__label">Proyecto activo</div>
        <div className="workspace-hero__name">
          {first ? first.name : "CMG AI Factory"}
        </div>
        <div className="workspace-hero__meta">
          <span className="workspace-hero__tag">
            📁 <span>{first ? first.key : "factory"}/</span>
          </span>
          {languages.map((lang) => (
            <span key={lang} className="workspace-hero__tag">
              🐍 <span>{lang}</span>
            </span>
          ))}
          {frameworks.map((fw) => (
            <span key={fw} className="workspace-hero__tag">
              🚀 <span>{fw}</span>
            </span>
          ))}
          {usesDocker && (
            <span className="workspace-hero__tag">
              🐳 <span>Docker habilitado</span>
            </span>
          )}
          <span className="workspace-hero__tag">
            📦{" "}
            <span>
              {projects.length}{" "}
              {projects.length === 1 ? "proyecto" : "proyectos"}
            </span>
          </span>
        </div>
      </div>
    </div>
  );
}

/* ── Sección de proyectos ── */

interface ProjectsSectionProps {
  projects: Project[];
}

function ProjectsSection({ projects }: ProjectsSectionProps) {
  return (
    <section className="panel" aria-labelledby="projects-heading">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2 id="projects-heading">Proyectos gestionados</h2>
          <p className="panel__subtitle">
            Repositorios que la fábrica puede intervenir con agentes.
          </p>
        </div>
        <span className="badge badge--accent">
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
  );
}

/* ── Pestaña de ejecuciones ── */

function ExecutionsTab() {
  const [activeExecutionId, setActiveExecutionId] = useState<string | null>(null);
  const [pipelineExecutionId, setPipelineExecutionId] = useState<string | null>(null);

  return (
    <>
      <RecentExecutions
        onOpen={(executionId) => {
          setPipelineExecutionId(null);
          setActiveExecutionId(executionId);
        }}
        onOpenPipeline={(executionId) => {
          // La vista del pipeline es donde viven las aprobaciones pendientes.
          setActiveExecutionId(null);
          setPipelineExecutionId(executionId);
        }}
      />
      {pipelineExecutionId ? (
        <PipelineView executionId={pipelineExecutionId} />
      ) : null}
      {activeExecutionId ? (
        <ExecutionTracker executionId={activeExecutionId} />
      ) : null}
    </>
  );
}
