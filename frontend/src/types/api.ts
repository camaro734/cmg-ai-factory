export interface HealthResponse {
  status: string;
}

export interface Project {
  key: string;
  name: string;
  languages: string[];
  frameworks: string[];
  uses_docker: boolean;
  capabilities: string[];
}

export interface ProjectListResponse {
  projects: Project[];
}

export interface PlanStep {
  order: number;
  description: string;
  kind: string;
}

export interface ExecutionPlan {
  work_request_id: string;
  project: string;
  agent: string;
  provider: string;
  model: string;
  risk: string;
  requires_human_approval: boolean;
  steps: PlanStep[];
  rationale: string[];
  unblock_condition: string | null;
}

export interface PlanRequest {
  description: string;
  project_hint: string;
}
