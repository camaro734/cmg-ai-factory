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
    <main>
      <h1>CMG AI Factory</h1>
      <p>Plataforma de ingeniería asistida por IA de CMG Hidráulica.</p>

      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <>
          <section>
            <h2>Proyectos gestionados</h2>
            <ul>
              {projects.map((project) => (
                <li key={project.key}>
                  <strong>{project.name}</strong> <span>({project.key})</span>
                </li>
              ))}
            </ul>
          </section>

          <TaskPlanner projects={projects} />
        </>
      )}
    </main>
  );
}
