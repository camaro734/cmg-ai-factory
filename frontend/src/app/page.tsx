/**
 * Página inicial (placeholder).
 *
 * Solo verifica que el frontend habla con el backend. La interfaz real de la
 * plataforma todavía no está implementada.
 */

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
      <p>Plataforma de ingeniería asistida por IA. Scaffold inicial.</p>

      <h2>Proyectos gestionados</h2>
      {error ? (
        <p role="alert">{error}</p>
      ) : (
        <ul>
          {projects.map((project) => (
            <li key={project.key}>
              <strong>{project.key}</strong> — rama base {project.default_branch}
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
