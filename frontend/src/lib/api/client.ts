import "server-only";

import type {
  AgentRun,
  AIProvider,
  AIProviderListResponse,
  AppliedResolution,
  ApplyResolutionBody,
  BlockResolution,
  CreateExecutionRequest,
  CreateProjectRequest,
  Delivery,
  DeliveryDecision,
  DesignChangesRequest,
  DeployRun,
  Execution,
  ExecutionListResponse,
  ExecutionPlan,
  HealthResponse,
  Me,
  NewProjectConfigResponse,
  Pipeline,
  PlanRequest,
  ProjectActivityResponse,
  ProjectChecksResponse,
  ProjectCreationListResponse,
  ProjectListResponse,
  ProjectPullsResponse,
  RefineRequestBody,
  RefineResult,
  ResearchChangesRequest,
  ResolveBlockBody,
  ProviderModelsResponse,
  RunAgentRequest,
  RunStatus,
  ScaffoldedProject,
  SetAIProviderCredentialRequest,
  StartPipelineRequest,
  TeamListResponse,
  TeamRoleModel,
  UpdateAIProviderSettingsRequest,
  UpdateTeamMemberRequest,
} from "@/types/api";

const BASE_URL = process.env.API_URL ?? "http://127.0.0.1:8000";
const API_KEY = process.env.AFA_FRONTEND_API_KEY;

/**
 * Error de una llamada al backend. Lleva el código HTTP y, si el backend lo
 * envió, el mensaje de negocio (`detail`). Nunca contiene rutas ni secretos: el
 * backend ya redacta sus respuestas de error.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string | null;

  constructor(status: number, detail: string | null) {
    super(detail ?? `El backend devolvió ${status}.`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function errorFrom(response: Response): Promise<ApiError> {
  let detail: string | null = null;
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      detail = body.detail;
    }
  } catch {
    // Sin cuerpo JSON: nos quedamos solo con el código de estado.
  }
  return new ApiError(response.status, detail);
}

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
    throw await errorFrom(response);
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
    throw await errorFrom(response);
  }

  return (await response.json()) as T;
}

async function put<T>(path: string, payload: unknown): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "PUT",
    headers: {
      ...headers(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
    cache: "no-store",
  });

  if (!response.ok) {
    throw await errorFrom(response);
  }

  return (await response.json()) as T;
}

async function del<T>(path: string): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "DELETE",
    headers: headers(),
    cache: "no-store",
  });

  if (!response.ok) {
    throw await errorFrom(response);
  }

  return (await response.json()) as T;
}

export const api = {
  health: () => get<HealthResponse>("/health"),
  me: () => get<Me>("/api/v1/me"),
  listProjects: () => get<ProjectListResponse>("/api/v1/projects"),
  createPlan: (payload: PlanRequest) =>
    post<ExecutionPlan>("/api/v1/orchestrator/plan", payload),
  // Refinamiento del CTO antes de planificar. Nunca bloquea: si el proveedor no
  // está configurado, el backend responde outcome="unavailable" con 200.
  refineRequest: (payload: RefineRequestBody) =>
    post<RefineResult>("/api/v1/orchestrator/refine", payload),
  // Resolución asistida de un plan bloqueado (ADR 0016). Solo administración.
  resolveBlock: (payload: ResolveBlockBody) =>
    post<BlockResolution>("/api/v1/orchestrator/resolve-block", payload),
  applyResolution: (payload: ApplyResolutionBody) =>
    post<AppliedResolution>("/api/v1/orchestrator/resolve-block/apply", payload),
  createExecution: (payload: CreateExecutionRequest) =>
    post<Execution>("/api/v1/executions", payload),
  listExecutions: () => get<ExecutionListResponse>("/api/v1/executions"),
  getExecutionRunStatus: (executionId: string) =>
    get<RunStatus>(`/api/v1/executions/${encodeURIComponent(executionId)}/run-status`),
  // Riesgo medio: confirmación simple, sin argumentos. Riesgo alto/crítico:
  // aprobación reforzada, exige `confirmed=true` y la frase de aprobación
  // exacta (la valida el backend; aquí solo se transporta).
  approveExecution: (
    executionId: string,
    confirmation?: { confirmed: boolean; confirmation_phrase: string },
  ) =>
    post<Execution>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/approve`,
      confirmation ?? {},
    ),
  prepareExecution: (executionId: string) =>
    post<Execution>(`/api/v1/executions/${encodeURIComponent(executionId)}/prepare`, {}),
  runClaudeAgent: (executionId: string, payload: RunAgentRequest) =>
    post<AgentRun>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/agents/claude`,
      payload,
    ),
  // Ruta asíncrona: responde en cuanto el registro nace en `running`. El
  // desenlace se sigue con `getExecutionRunStatus`.
  startClaudeAgent: (executionId: string, payload: RunAgentRequest) =>
    post<AgentRun>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/agents/claude/start`,
      payload,
    ),
  getAgentRun: (agentRunId: string) =>
    get<AgentRun>(`/api/v1/agent-runs/${encodeURIComponent(agentRunId)}`),
  // Pipeline del ciclo de vida completo (ADR 0014). `startPipeline` lanza el
  // pipeline en segundo plano sobre una ejecución preparada: responde 202 con el
  // registro en `running`. `getPipeline` consulta su estado y sus fases (para
  // sondearlo). Ninguna respuesta lleva la descripción, el prompt ni el diff.
  // Aprobación de un clic y autodespliegue (ADR 0017). Solo administración.
  approveDelivery: (executionId: string) =>
    post<DeliveryDecision>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/approve-delivery`,
      {},
    ),
  rejectDelivery: (executionId: string, reason: string) =>
    post<Execution>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/reject-delivery`,
      { reason },
    ),
  startDeploy: () => post<DeployRun>("/api/v1/deploys", {}),
  getDeploy: (deployId: string) =>
    get<DeployRun>(`/api/v1/deploys/${encodeURIComponent(deployId)}`),
  startPipeline: (executionId: string, payload: StartPipelineRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline`,
      payload,
    ),
  getPipeline: (executionId: string) =>
    get<Pipeline>(`/api/v1/executions/${encodeURIComponent(executionId)}/pipeline`),
  // Aprobación de la fase de investigación (ADR 0020). El informe se aprueba,
  // se pide más (el investigador amplía) o se salta; los tres reanudan el pipeline.
  approveResearch: (executionId: string, payload: StartPipelineRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/research/approve`,
      payload,
    ),
  requestMoreResearch: (executionId: string, payload: ResearchChangesRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/research/changes`,
      payload,
    ),
  skipResearch: (executionId: string, payload: StartPipelineRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/research/skip`,
      payload,
    ),
  // Aprobación de la fase de diseño (ADR 0019). El mockup se aprueba, se piden
  // cambios (el diseñador itera) o se salta; los tres reanudan el pipeline.
  approveDesign: (executionId: string, payload: StartPipelineRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/design/approve`,
      payload,
    ),
  requestDesignChanges: (executionId: string, payload: DesignChangesRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/design/changes`,
      payload,
    ),
  skipDesign: (executionId: string, payload: StartPipelineRequest) =>
    post<Pipeline>(
      `/api/v1/executions/${encodeURIComponent(executionId)}/pipeline/design/skip`,
      payload,
    ),
  // Entrega: commit, push y Pull Request. Todo en el servidor; la credencial de
  // GitHub nunca llega al navegador.
  deliverExecution: (executionId: string) =>
    post<Delivery>(`/api/v1/executions/${encodeURIComponent(executionId)}/delivery`, {}),
  // Proveedores de IA (administración). Ninguna respuesta lleva la credencial;
  // `setAIProviderCredential` es el único método que ENVÍA un secreto, y lo hace
  // desde el servidor: nunca vuelve al navegador (ver `AIProvider`).
  listAIProviders: () => get<AIProviderListResponse>("/api/v1/admin/ai-providers"),
  updateAIProviderSettings: (providerId: string, payload: UpdateAIProviderSettingsRequest) =>
    put<AIProvider>(
      `/api/v1/admin/ai-providers/${encodeURIComponent(providerId)}`,
      payload,
    ),
  setAIProviderCredential: (providerId: string, payload: SetAIProviderCredentialRequest) =>
    put<AIProvider>(
      `/api/v1/admin/ai-providers/${encodeURIComponent(providerId)}/credential`,
      payload,
    ),
  removeAIProviderCredential: (providerId: string) =>
    del<AIProvider>(`/api/v1/admin/ai-providers/${encodeURIComponent(providerId)}/credential`),
  testAIProviderConnection: (providerId: string) =>
    post<AIProvider>(
      `/api/v1/admin/ai-providers/${encodeURIComponent(providerId)}/test`,
      {},
    ),
  // Plantilla de equipo editable (ADR 0018). `team` es la fuente única de verdad
  // del roster (catálogo real). `updateTeamMember` reasigna proveedor/modelo
  // (solo admin). `listProviderModels` alimenta el selector de modelos vivo.
  team: () => get<TeamListResponse>("/api/v1/team"),
  updateTeamMember: (role: string, payload: UpdateTeamMemberRequest) =>
    put<TeamRoleModel>(`/api/v1/team/${encodeURIComponent(role)}`, payload),
  listProviderModels: (providerId: string) =>
    get<ProviderModelsResponse>(
      `/api/v1/providers/${encodeURIComponent(providerId)}/models`,
    ),
  // Dashboard de proyecto — shell /factory (nuevas rutas)
  getProjectPulls: (projectKey: string) =>
    get<ProjectPullsResponse>(`/api/v1/projects/${encodeURIComponent(projectKey)}/pulls`),
  getProjectChecks: (projectKey: string) =>
    get<ProjectChecksResponse>(`/api/v1/projects/${encodeURIComponent(projectKey)}/checks`),
  getProjectActivity: (projectKey: string) =>
    get<ProjectActivityResponse>(`/api/v1/projects/${encodeURIComponent(projectKey)}/activity`),
  // Creación de proyectos nuevos desde cero: genera un scaffold vacío (y, si el
  // cofre tiene sesión, un repositorio remoto) y persiste el registro de la
  // creación, para que luego aparezca en el selector de proyectos.
  getNewProjectConfig: () => get<NewProjectConfigResponse>("/api/v1/projects/new/config"),
  listProjectCreations: () => get<ProjectCreationListResponse>("/api/v1/projects/new"),
  createProject: (payload: CreateProjectRequest) =>
    post<ScaffoldedProject>("/api/v1/projects/new", payload),
};
