import { api } from "@/lib/api/client";
import { FactorySidebar } from "@/app/factory/factory-sidebar";
import type { Project, ScaffoldedProject } from "@/types/api";

export default async function FactoryLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  let projects: Project[] = [];
  try {
    projects = (await api.listProjects()).projects;
  } catch {
    // Si el backend no responde, el shell sigue funcionando sin proyectos
  }

  let isAdmin = false;
  try {
    isAdmin = (await api.me()).role === "admin";
  } catch {
    isAdmin = false;
  }

  // Solo administración crea proyectos; consultar lo ya creado lo tiene
  // también operador. Un viewer recibe 403 y la lista queda vacía.
  let scaffoldedProjects: ScaffoldedProject[] = [];
  try {
    scaffoldedProjects = (await api.listProjectCreations()).projects;
  } catch {
    scaffoldedProjects = [];
  }

  return (
    <div className="sf-shell">
      {/* Top nav */}
      <nav className="sf-topnav">
        <div className="sf-topnav-logo">
          CMG<span> AI Factory</span>
        </div>
        <div className="sf-topnav-sep" />
        <div className="sf-topnav-spacer" />
      </nav>

      <div className="sf-layout">
        <FactorySidebar
          projects={projects}
          scaffoldedProjects={scaffoldedProjects}
          isAdmin={isAdmin}
        />
        <main className="sf-main">{children}</main>
      </div>
    </div>
  );
}
