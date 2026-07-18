/** Tipos espejo de los schemas de la API v1 del backend. */

export interface HealthResponse {
  status: string;
  version: string;
  environment: string;
}

export interface Project {
  key: string;
  repository: string;
  workspaces: string;
  default_branch: string;
  production_access: boolean;
}

export interface ProjectListResponse {
  projects: Project[];
}
