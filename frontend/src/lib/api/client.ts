import "server-only";

import type { HealthResponse, ProjectListResponse } from "@/types/api";

const BASE_URL = process.env.API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.AFA_FRONTEND_API_KEY;

async function get<T>(path: string): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };

  if (API_KEY) {
    headers["X-API-Key"] = API_KEY;
  }

  const response = await fetch(`${BASE_URL}${path}`, {
    headers,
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
