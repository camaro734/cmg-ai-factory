import Link from "next/link";
import { api } from "@/lib/api/client";
import { NewProjectForm } from "@/app/factory/projects/new/new-project-form";
import type { NewProjectConfigResponse } from "@/types/api";

export default async function NewProjectPage() {
  let isAdmin = false;
  try {
    isAdmin = (await api.me()).role === "admin";
  } catch {
    isAdmin = false;
  }

  if (!isAdmin) {
    return (
      <div className="sf-page npf-page">
        <div className="npf-breadcrumb">
          <Link href="/factory/projects">Proyectos</Link>
          <span className="npf-sep">›</span>
          <span className="npf-current">Nuevo proyecto</span>
        </div>
        <div className="npf-gate">
          Crear un proyecto nuevo desde cero es una acción exclusiva de administración.
        </div>
      </div>
    );
  }

  let config: NewProjectConfigResponse | null = null;
  try {
    config = await api.getNewProjectConfig();
  } catch {
    config = null;
  }

  return <NewProjectForm config={config} />;
}
