import "server-only";

import type {
  ExecutionPlan,
  HealthResponse,
  PlanRequest,
  ProjectListResponse,
} from "@/types/api";

const BASE_URL = process.env.API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.AFA_FRONTEND_API_KEY;

function headers(): Record<string, string> {
  const result: Record<string, string> = {
    Accept: "application/json",
  };

  if (API_KEY) {
    result["X-API-Key"] = API_KEY;
  }

  return result;
}

async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    headers: headers(),
    cache: "no-store",
  });

  if (!response.ok) {
    throw new Error(`GET ${path} devolvió ${response.status}`);
  }

  return (await response.json()) as T;
}

async function post<T>(path: string, payload: unknown): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: {
      ...headers(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    cache: "no-store",
  });

  if (!response.ok) {
    throw new Error(`POST ${path} devolvió ${response.status}`);
  }

  return (await response.json()) as T;
}

export const api = {
  health: () => get<HealthResponse>("/health"),
  listProjects: () => get<ProjectListResponse>("/api/v1/projects"),
  createPlan: (payload: PlanRequest) =>
    post<ExecutionPlan>("/api/v1/orchestrator/plan", payload),
};
