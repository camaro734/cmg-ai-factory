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
  affected_areas: string[];
  required_security_measures: string[];
  plan_fingerprint: string;
}

export interface Me {
  principal_id: string;
  role: string;
}

export interface PlanRequest {
  description: string;
  project_hint: string;
}

export interface CreateExecutionRequest {
  work_request_id: string;
  description: string;
  project_hint: string;
  plan_fingerprint: string;
}

export interface ExecutionStep {
  order: number;
  kind: string;
}

export interface Execution {
  execution_id: string;
  work_request_id: string;
  project_key: string;
  agent: string;
  risk: string;
  requires_human_approval: boolean;
  status: string;
  branch: string;
  steps: ExecutionStep[];
  step_count: number;
  plan_fingerprint: string;
  description_digest: string;
  created_at: string;
  created_by: string;
  updated_at: string;
  approved_at: string | null;
  approved_by: string | null;
  cancelled_at: string | null;
  cancelled_by: string | null;
  workspace_id: string | null;
  failure_reason: string | null;
  warnings: string[];
}

export interface RunAgentRequest {
  agent_run_request_id: string;
  description: string;
  project_hint: string;
  plan_fingerprint: string;
}

export interface WorkspaceChanges {
  files_modified: number;
  files_created: number;
  files_deleted: number;
  lines_added: number;
  lines_removed: number;
  paths: string[];
  paths_truncated: boolean;
}

export interface AgentRun {
  agent_run_id: string;
  agent_run_request_id: string;
  execution_id: string;
  workspace_id: string;
  project_key: string;
  model: string;
  status: string;
  exit_code: number | null;
  timeout_seconds: number;
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  requested_by: string;
  prompt_digest: string;
  plan_fingerprint: string;
  prompt_chars: number;
  stdout: string;
  stderr: string;
  stdout_truncated: boolean;
  stderr_truncated: boolean;
  changes: WorkspaceChanges | null;
  warnings: string[];
}

/** Resultado del flujo "aprobar y ejecutar con Claude" que devuelve /api/execute. */
export interface ExecuteResult {
  execution: Execution;
  agent_run: AgentRun;
}

export interface PullRequestInfo {
  number: number;
  url: string;
  title: string;
  branch: string;
}

export interface DeliveryPhase {
  name: string;
  status: string;
  detail: string | null;
}

/** Resultado de la fase de entrega (commit, push, Pull Request). */
export interface Delivery {
  execution_id: string;
  project_key: string;
  branch: string;
  base_branch: string;
  status: string;
  phases: DeliveryPhase[];
  commit_message: string;
  started_at: string;
  finished_at: string;
  pull_request: PullRequestInfo | null;
  warnings: string[];
}

/** Lista de ejecuciones registradas (usada para "Ejecuciones recientes"). */
export interface ExecutionListResponse {
  executions: Execution[];
}

/**
 * Estado agregado de una ejecución en segundo plano: combina la ejecución, su
 * agente más reciente y su entrega más reciente en una única fase, pensada
 * para sondearse periódicamente (`GET /executions/{id}/run-status`).
 */
export interface RunStatus {
  execution_id: string;
  phase: string;
  agent_run_id: string | null;
  agent_run_status: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  exit_code: number | null;
  changes: WorkspaceChanges | null;
  pull_request: PullRequestInfo | null;
  error: string | null;
  warnings: string[];
}

/** `RunStatus` más el modelo del agente, que el estado agregado no incluye. */
export interface TrackedRunStatus extends RunStatus {
  model: string | null;
}

// --- Proveedores de IA (administración) -------------------------------
//
// Igual que en el backend: ninguna RESPUESTA lleva la credencial. La interfaz
// solo sabe si hay una guardada (`has_credential`), cuándo (`credential_updated_at`)
// y una pista de qué clave es (`credential_hint`, los últimos caracteres). El
// único punto por el que un secreto ENTRA es `SetAIProviderCredentialRequest`.

export interface ProviderConnectionTestResult {
  tested_at: string;
  tested_by: string;
  success: boolean;
  detail: string;
}

export interface AIProvider {
  provider_id: string;
  enabled: boolean;
  display_name: string;
  base_url: string | null;
  default_model: string | null;
  default_voice_id: string | null;
  default_voice_model: string | null;
  timeout_seconds: number;
  max_retries: number;
  has_credential: boolean;
  credential_updated_at: string | null;
  /** Pista NO sensible: los últimos caracteres de la clave guardada. Nunca el
   * valor completo. `null` si no hay credencial. */
  credential_hint: string | null;
  is_configured: boolean;
  requires_base_url: boolean;
  supports_voice_settings: boolean;
  last_test: ProviderConnectionTestResult | null;
  updated_at: string;
  updated_by: string;
}

export interface AIProviderListResponse {
  providers: AIProvider[];
}

/** Cuerpo de `PUT /api/v1/admin/ai-providers/{id}`. Nunca lleva credencial. */
export interface UpdateAIProviderSettingsRequest {
  enabled: boolean;
  display_name: string;
  base_url: string | null;
  default_model: string | null;
  default_voice_id: string | null;
  default_voice_model: string | null;
  timeout_seconds: number;
  max_retries: number;
}

/** Cuerpo de `PUT /api/v1/admin/ai-providers/{id}/credential`. El único punto
 * por el que un secreto entra; nunca vuelve en ninguna respuesta. */
export interface SetAIProviderCredentialRequest {
  secret: string;
}
