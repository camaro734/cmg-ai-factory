/**
 * Cliente tipado del backend.
 *
 * Sin autenticación todavía: cuando se añada, la cabecera correspondiente se
 * inyecta aquí y en ningún otro sitio.
 */

import type { HealthResponse, ProjectListResponse } from "@/types/api";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    headers: { Accept: "application/json" },
    cache: "no-store",
  });

  if (!response.ok) {
    throw new Error(`GET ${path} devolvió ${response.status}`);
  }

  return (await response.json()) as T;
}

export const api = {
  health: () => get<HealthResponse>("/health"),
  listProjects: () => get<ProjectListResponse>("/api/v1/projects"),
};
