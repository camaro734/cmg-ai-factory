"use client";

import { useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { AIProvidersPanel } from "@/app/ai-providers-panel";
import { ExecutionTracker } from "@/app/execution-tracker";
import { PipelineView } from "@/app/pipeline-view";
import { RecentExecutions } from "@/app/recent-executions";
import { TaskPlanner } from "@/app/task-planner";
import { TeamPanel } from "@/app/team-panel";
import type { AIProvider, Project } from "@/types/api";

const BASE_TABS = [
  { id: "planner", label: "Planificador" },
  { id: "executions", label: "Ejecuciones" },
  { id: "team", label: "Equipo" },
] as const;

const ADMIN_TAB = { id: "admin", label: "Proveedores IA" } as const;

type TabId = (typeof BASE_TABS)[number]["id"] | "admin";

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

  const tabs = isAdmin ? [...BASE_TABS, ADMIN_TAB] : [...BASE_TABS];

  function navigate(tab: TabId) {
    const params = new URLSearchParams(searchParams.toString());
    params.set("tab", tab);
    router.replace(`${pathname}?${params.toString()}`);
  }

  return (
    <>
      <nav className="tab-nav" aria-label="Secciones principales">
        <div className="tab-nav__inner" role="tablist">
          {tabs.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                id={`tab-${tab.id}`}
                aria-controls={`panel-${tab.id}`}
                className={
                  isActive ? "tab-nav__tab tab-nav__tab--active" : "tab-nav__tab"
                }
                onClick={() => navigate(tab.id)}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </nav>

      <main className="page-content">
        {activeTab === "planner" && (
          <div
            role="tabpanel"
            id="panel-planner"
            aria-labelledby="tab-planner"
            className="tab-panel"
          >
            {projectsError ? (
              <div className="alert alert--error" role="alert">
                {projectsError}
              </div>
            ) : (
              <>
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
            aria-labelledby="tab-executions"
            className="tab-panel"
          >
            <ExecutionsTab />
          </div>
        )}

        {activeTab === "team" && (
          <div
            role="tabpanel"
            id="panel-team"
            aria-labelledby="tab-team"
            className="tab-panel"
          >
            <TeamPanel isAdmin={isAdmin} providers={aiProviders} />
          </div>
        )}

        {activeTab === "admin" && isAdmin && (
          <div
            role="tabpanel"
            id="panel-admin"
            aria-labelledby="tab-admin"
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
    </>
  );
}

interface ProjectsSectionProps {
  projects: Project[];
}

function ProjectsSection({ projects }: ProjectsSectionProps) {
  return (
    <section className="panel">
      <div className="panel__header">
        <div className="panel__title-group">
          <h2>Proyectos gestionados</h2>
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
      />
      {pipelineExecutionId ? <PipelineView executionId={pipelineExecutionId} /> : null}
      {activeExecutionId ? (
        <ExecutionTracker executionId={activeExecutionId} />
      ) : null}
    </>
  );
}
