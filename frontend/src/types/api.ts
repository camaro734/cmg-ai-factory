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
  /** Regla que clasificó el plan, en lenguaje claro (ADR 0016, punto 3). */
  classification_rule: string;
  /** Categoría del bloqueo si el plan está bloqueado; null si no (ADR 0016). */
  block_category: "secret_mutation" | "frontier" | null;
  /** La tarea es visual: el pipeline insertará la fase de diseño (ADR 0019). */
  visual: boolean;
  /** La tarea lleva investigación previa (ADR 0020): fase de investigación al principio. */
  research: boolean;
  plan_fingerprint: string;
}

/** Tipos de opción de resolución de un bloqueo (ADR 0016). */
export type ResolutionOptionType =
  | "unblock_as_is"
  | "reformulate"
  | "split"
  | "keep_blocked";

export interface ResolutionOption {
  type: ResolutionOptionType;
  title: string;
  implication: string;
  risk: string;
  justification: string | null;
  reformulated_description: string | null;
  safe_description: string | null;
  pending_note: string | null;
}

export interface BlockResolution {
  business_reason: string;
  options: ResolutionOption[];
}

export interface AppliedResolution {
  action: string;
  executable_plan: ExecutionPlan | null;
  unblocked: boolean;
  pending_note: string | null;
}

// --- Aprobación de un clic y autodespliegue (ADR 0017) ---------------------

export interface DeliveryDecision {
  execution_id: string;
  execution_status: string;
  outcome: string;
  deploy_id: string | null;
}

export type DeployPhaseName =
  | "drain"
  | "pull"
  | "dependencies"
  | "migrations"
  | "frontend_build"
  | "restart"
  | "healthcheck"
  | "rollback";

export type DeployStatus = "running" | "succeeded" | "rolled_back" | "failed";

export interface DeployPhase {
  name: DeployPhaseName;
  status: string;
  detail: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface DeployRun {
  deploy_id: string;
  status: DeployStatus;
  trigger: string;
  triggered_by: string;
  execution_id: string | null;
  from_commit: string | null;
  to_commit: string | null;
  started_at: string;
  updated_at: string;
  finished_at: string | null;
  failure_reason: string | null;
  rolled_back: boolean;
  log: string[];
  phases: DeployPhase[];
}

export interface Me {
  principal_id: string;
  role: string;
}

// --- Refinamiento de la petición (paso previo al plan, ADR 0013) ------
//
// El CTO analiza la petición antes de planificar. `outcome` amplía las tres
// salidas del análisis con `unavailable`: no es un desenlace real, sino la señal
// de que el CTO no pudo correr (proveedor sin configurar). El cliente la trata
// como "planifica directo, sin refinar", de modo que el paso nunca bloquea.

export type RefineOutcome = "clear" | "questions" | "unfeasible" | "unavailable";

export interface RefineQuestion {
  question: string;
  /** Opciones sugeridas (atajos clicables). Vacío = pregunta abierta. Siempre
   * se admite texto libre además de estas. */
  options: string[];
}

export interface RefineResult {
  outcome: RefineOutcome;
  /** Reformulación mejorada (solo si outcome=clear). */
  refined_description: string | null;
  questions: RefineQuestion[];
  /** Por qué es inviable (solo si outcome=unfeasible). */
  reason: string | null;
}

/** Una respuesta previa del usuario, para iterar el refinamiento. */
export interface RefinementAnswer {
  question: string;
  answer: string;
}

/** Cuerpo de `POST /api/refine`. */
export interface RefineRequestBody {
  description: string;
  project_hint: string;
  answers: RefinementAnswer[];
}

export interface PlanRequest {
  description: string;
  project_hint: string;
  /** Toggle "Tarea visual" (ADR 0019): null/omitido = heurística; true/false la fuerza. */
  visual?: boolean | null;
  /** Toggle "Investigar antes" (ADR 0020): misma semántica que `visual`. */
  research?: boolean | null;
}

export interface CreateExecutionRequest {
  work_request_id: string;
  description: string;
  project_hint: string;
  plan_fingerprint: string;
  /** Desbloqueo por administrador (ADR 0016). Requiere permiso y justificación. */
  unblocked?: boolean;
  unblock_justification?: string;
  /** Toggle "Tarea visual" (ADR 0019): el servidor recalcula el valor autoritativo. */
  visual?: boolean | null;
  /** Toggle "Investigar antes" (ADR 0020): misma semántica que `visual`. */
  research?: boolean | null;
  /** Toggle "Publicar automáticamente" (ADR 0022): decisión explícita del creador. */
  auto_publish?: boolean;
}

export interface ResolveBlockBody {
  description: string;
  project_hint?: string;
}

export interface ApplyResolutionBody {
  description: string;
  project_hint?: string;
  option: ResolutionOption;
  options_offered: ResolutionOptionType[];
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
  /** La tarea publicará sola al terminar en verde (ADR 0022). Opcional: los
   * registros anteriores al campo no lo traen. */
  auto_publish?: boolean;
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

// --- Pipeline del ciclo de vida completo (ADR 0014) -------------------
//
// Espejo de `PipelineResponse` del backend. Ninguna respuesta lleva la
// descripción, el prompt, el diff ni rutas absolutas: solo recuentos de cambios
// (rutas relativas), hallazgos de seguridad ya redactados, el resultado de cada
// verificación y el informe del revisor ya redactado.

/** Fases del pipeline, en orden canónico (conjunto cerrado). */
export type PipelinePhaseName =
  | "prepare_workspace"
  | "preflight"
  | "developer"
  | "security"
  | "verifications"
  | "qa"
  | "reviewer"
  | "delivery";

export type PipelinePhaseStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "skipped"
  | "vetoed";

/** Estado global del pipeline; refleja el de la ejecución que lo lleva. */
export type PipelineStatus =
  | "running"
  | "awaiting_research_approval"
  | "awaiting_design_approval"
  | "awaiting_approval"
  | "security_vetoed"
  | "failed";

/** Estado de la fase de investigación previa (ADR 0020). */
export type ResearchStatus =
  | "running"
  | "awaiting_approval"
  | "approved"
  | "skipped"
  | "vetoed"
  | "failed";

/** Un hallazgo del informe de investigación, ya saneado por el backend (ADR 0020). */
export interface ResearchFinding {
  claim: string;
  relevance: string;
  /** URL http(s) de la fuente, o null si viene del conocimiento del modelo. */
  source_url: string | null;
}

export interface DiscardedReference {
  reference: string;
  reason: string;
}

/** El informe estructurado de una ronda de investigación (ADR 0020). */
export interface ResearchReport {
  findings: ResearchFinding[];
  recommendations: string[];
  risks: string[];
  discarded: DiscardedReference[];
  used_web_search: boolean;
  queries_used: number;
  limitations: string | null;
}

export interface ResearchRound {
  round: number;
  report: ResearchReport;
  feedback: string | null;
  created_at: string | null;
}

/** La fase de investigación previa, con sus rondas (ADR 0020). */
export interface ResearchPhase {
  status: ResearchStatus;
  approved_round: number | null;
  started_at: string | null;
  finished_at: string | null;
  rounds: ResearchRound[];
}

/** Estado de la fase de diseño de una tarea visual (ADR 0019). */
export type DesignStatus =
  | "running"
  | "awaiting_approval"
  | "approved"
  | "skipped"
  | "failed";

/** Una ronda de la fase de diseño y su mockup (ADR 0019). El `mockup_html` viene
 * ya validado por el backend; aun así se renderiza SIEMPRE en un iframe sandbox. */
export interface DesignRound {
  round: number;
  mockup_html: string;
  notes: string;
  feedback: string | null;
  created_at: string | null;
}

/** La fase de diseño de una tarea visual, con sus rondas (ADR 0019). */
export interface DesignPhase {
  status: DesignStatus;
  approved_round: number | null;
  started_at: string | null;
  finished_at: string | null;
  rounds: DesignRound[];
}

export interface PipelinePhase {
  name: PipelinePhaseName;
  status: PipelinePhaseStatus;
  detail: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface SecurityFinding {
  kind: string;
  detail: string;
}

export interface SecurityOutcome {
  /** "approve" | "veto". */
  decision: string;
  findings: SecurityFinding[];
}

export interface Verification {
  name: string;
  status: string;
  exit_code: number | null;
}

/** Informe del revisor: markdown ya redactado y su ruta relativa en reports/. */
export interface ReportArtifact {
  path: string;
  markdown: string;
}

/** Una ronda de corrección automática y su salida tipada (ADR 0015). */
export interface RepairRound {
  attempt: number;
  phases: PipelinePhase[];
  developer_agent_run_id: string | null;
  security: SecurityOutcome | null;
  verifications: Verification[];
  changes: WorkspaceChanges | null;
}

export interface Pipeline {
  execution_id: string;
  project_key: string;
  branch: string;
  status: PipelineStatus;
  phases: PipelinePhase[];
  started_at: string;
  updated_at: string;
  finished_at: string | null;
  requested_by: string;
  failure_reason: string | null;
  developer_agent_run_id: string | null;
  security: SecurityOutcome | null;
  verifications: Verification[];
  changes: WorkspaceChanges | null;
  report: ReportArtifact | null;
  pull_request: PullRequestInfo | null;
  warnings: string[];
  /** Rondas de corrección automática (ADR 0015). Vacío si la ronda inicial pasó. */
  repairs: RepairRound[];
  /** En qué ronda se logró el verde: 0 = inicial, N = corrección N; null si no. */
  resolved_attempt: number | null;
  /** Coste acumulado (presupuesto asignado al developer, inicial + correcciones). */
  budget_usd: number;
  /** Fase de diseño de una tarea visual (ADR 0019); null en una tarea no visual. */
  design: DesignPhase | null;
  /** Fase de investigación previa (ADR 0020); null en una tarea sin "Investigar antes". */
  research: ResearchPhase | null;
}

/** Cuerpo de `POST /api/v1/executions/{id}/pipeline`. La descripción se reenvía
 * pero el backend no confía en ella: recalcula el plan y exige que la huella
 * coincida con la de la ejecución. */
export interface StartPipelineRequest {
  description: string;
  plan_fingerprint: string;
  project_hint?: string | null;
}

/** Cuerpo de `POST .../pipeline/design/changes` (ADR 0019): añade el feedback libre
 * con el que el diseñador itera el mockup. */
export interface DesignChangesRequest extends StartPipelineRequest {
  feedback: string;
}

/** Cuerpo de `POST .../pipeline/research/changes` (ADR 0020): añade el texto de
 * "pedir más" con el que el investigador amplía el informe. */
export interface ResearchChangesRequest extends StartPipelineRequest {
  feedback: string;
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

// --- Plantilla de equipo editable (ADR 0018) --------------------------------

/** Un rol tal y como lo devuelve `GET /api/v1/team`: el catálogo realmente
 * cargado. Nunca lleva credenciales. */
export interface TeamRoleModel {
  role: string;
  name: string;
  description: string;
  provider: string;
  model: string;
  /** "llm_provider" | "claude_code_adapter". */
  execution: string;
  provider_locked: boolean;
}

export interface TeamListResponse {
  roles: TeamRoleModel[];
}

/** Cuerpo de `PUT /api/v1/team/{rol}`. */
export interface UpdateTeamMemberRequest {
  provider: string;
  model: string;
}

// --- Dashboard de proyecto (/factory shell) --------------------------------

export interface ProjectPullRequest {
  number: number;
  url: string;
  title: string;
  branch: string;
  execution_id: string;
  opened_at: string | null;
}

export interface ProjectPullsResponse {
  project_key: string;
  pull_requests: ProjectPullRequest[];
}

export interface ProjectVerification {
  name: string;
  status: string;
  exit_code: number | null;
}

export interface ProjectChecksResponse {
  project_key: string;
  pipeline_execution_id: string | null;
  pipeline_status: string | null;
  updated_at: string | null;
  verifications: ProjectVerification[];
}

export interface ProjectActivityItem {
  execution_id: string;
  branch: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectActivityResponse {
  project_key: string;
  executions: ProjectActivityItem[];
}

export interface ProviderModel {
  id: string;
  display_name: string | null;
}

/** `GET /api/v1/providers/{id}/models`. `available=false` cuando no se pudo
 * listar: el selector cae a texto libre. */
export interface ProviderModelsResponse {
  available: boolean;
  models: ProviderModel[];
}

// --- Creación de proyectos nuevos desde cero -------------------------------
//
// Genera un scaffold vacío (y, si el cofre tiene sesión, un repositorio remoto)
// y persiste el registro de la creación. Espejo de
// `backend/app/api/v1/project_creation_schemas.py`. Exclusivo de administración
// (crear); consultar lo ya creado lo tiene también operador.

export type StackTemplate = "fastapi-nextjs" | "fastapi-only" | "nextjs-only";

export type RepoVisibility = "private" | "public";

export type ProjectCreationStatus = "scaffolded" | "repository_created";

/** Mismo conjunto que `Capability` del catálogo (`project_capabilities.py`):
 * una capacidad solo se declara si el proyecto tiene lo que la hace posible. */
export type Capability =
  | "read"
  | "create_workspace"
  | "modify_code"
  | "run_tests"
  | "open_pull_request";

/** Mismo conjunto cerrado que `CommandName` del catálogo (`project_command.py`). */
export type CommandName =
  | "test"
  | "lint"
  | "typecheck"
  | "build"
  | "compose_config"
  | "prepare_backend"
  | "prepare_frontend";

/** Un comando tal y como lo escribe la persona en el formulario: una línea de
 * shell. El backend la trocea a argumentos (`shlex.split`); nunca se ejecuta
 * como cadena. */
export interface CommandInput {
  name: CommandName;
  command: string;
  workdir?: string;
}

export interface CreateProjectRequest {
  slug: string;
  name: string;
  description?: string;
  stack: StackTemplate;
  python_version?: string;
  node_version?: string;
  repo_visibility?: RepoVisibility;
  capabilities?: Capability[];
  commands?: CommandInput[];
}

/** Un comando ya persistido: la lista de argumentos real (`argv`), nunca una
 * cadena de shell. */
export interface CommandOutput {
  name: CommandName;
  argv: string[];
  workdir: string;
}

export interface ScaffoldedProject {
  creation_id: string;
  slug: string;
  name: string;
  description: string;
  stack: StackTemplate;
  python_version: string;
  node_version: string;
  repo_visibility: RepoVisibility;
  repository_url: string | null;
  status: ProjectCreationStatus;
  created_at: string;
  created_by: string;
  capabilities: Capability[];
  commands: CommandOutput[];
  warnings: string[];
}

export interface ProjectCreationListResponse {
  projects: ScaffoldedProject[];
}

/** Estado del cofre para la creación de repositorios remotos (`GET
 * /api/v1/projects/new/config`). Ni la organización ni la disponibilidad de la
 * sesión son secretos. */
export interface NewProjectConfigResponse {
  repository_creation_available: boolean;
  repo_owner: string | null;
  default_python_version: string;
  default_node_version: string;
}
