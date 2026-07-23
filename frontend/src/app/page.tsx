import { Suspense } from "react";

import { AppTabs } from "@/app/app-tabs";
import { api } from "@/lib/api/client";
import type { AIProvider, Project } from "@/types/api";

export default async function Home() {
  let projects: Project[] = [];
  let projectsError: string | null = null;

  try {
    projects = (await api.listProjects()).projects;
  } catch {
    projectsError = "No se ha podido contactar con el backend.";
  }

  let isAdmin = false;
  let aiProviders: AIProvider[] = [];
  let aiProvidersError: string | null = null;

  try {
    const me = await api.me();
    isAdmin = me.role === "admin";
  } catch {
    isAdmin = false;
  }

  // "Proveedores de IA" es exclusivo de administración: el rol se decide en el
  // servidor (api.me) y los datos solo se cargan para admin, nunca viajan al cliente.
  if (isAdmin) {
    try {
      aiProviders = (await api.listAIProviders()).providers;
    } catch {
      aiProvidersError = "No se han podido cargar los proveedores de IA.";
    }
  }

  return (
    <div className="app-shell">
      <Suspense
        fallback={
          <div className="app-main">
            <div className="topbar">
              <span className="topbar-title">CMG AI Factory</span>
            </div>
            <div className="app-content">
              <p className="plan-result__hint">Cargando…</p>
            </div>
          </div>
        }
      >
        <AppTabs
          projects={projects}
          isAdmin={isAdmin}
          aiProviders={aiProviders}
          aiProvidersError={aiProvidersError}
          projectsError={projectsError}
        />
      </Suspense>
    </div>
  );
}
