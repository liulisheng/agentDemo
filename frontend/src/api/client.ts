const DEFAULT_FAKE_USER = import.meta.env.VITE_FAKE_USER ?? 'admin-local'

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly details?: Record<string, unknown>,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export interface Page<T> {
  items: T[]
  next_cursor?: string | null
}

export interface DigitalEmployeeSummary {
  id: string
  tenant_id: string
  name: string
  role_name: string
  description: string
  status: string
  published_to_gallery: boolean
  resource_counts: {
    knowledge_base: number
    skill: number
    sop: number
    tool?: number
  }
}

export interface EmployeeVersionRef {
  skill_id?: string
  tool_id?: string
  resource_id?: string
  version: number
}

export interface EmployeeVersion {
  employee_id: string
  tenant_id: string
  version: number
  system_prompt: string
  skill_ids: string[]
  tool_ids: string[]
  skill_version_refs: EmployeeVersionRef[]
  tool_version_refs: EmployeeVersionRef[]
  status: string
}

export interface DigitalEmployeeDetail extends DigitalEmployeeSummary {
  version_count: number
  latest_published_version: { version: number; status: string } | null
}

export interface SkillSummary {
  id: string
  tenant_id: string
  name: string
  skill_type: string
  instruction: string
  allowed_tool_ids: string[]
  allowed_tool_versions: { tool_id: string; version: number }[]
  version: number
  status: string
  content_format?: 'INLINE' | 'FILE_PACKAGE'
  entry_path?: string | null
  file_manifest_sha256?: string | null
}

export interface ToolSummary {
  id: string
  tenant_id: string
  name: string
  description: string
  version: number
  status: string
  protocol: string
  requires_recipient_credentials: boolean
  credentials_configured: boolean
  input_schema: Record<string, unknown>
}

export interface ExecutionProfileSummary {
  id: string
  tenant_id?: string
  version?: number
  engine_name: string
  engine_available?: boolean
  engine_execution_mode?: 'SIMULATION' | 'NATIVE' | null
  runtime_policy_supported?: boolean
  unsupported_runtime_fields?: string[]
  model_alias: string | null
  tool_policy?: string[]
  context_policy?: string
  model_route_id?: string | null
  workspace_profile_id?: string | null
  workspace_profile_version?: number | null
  sandbox_profile_id?: string | null
  sandbox_profile_version?: number | null
  approval_policy?: string
  status: string
}

export interface ModelRouteSummary {
  route_id: string
  tenant_id?: string
  alias: string
  status: string
  route_version?: number
  authorization_source?: string
  profile: {
    model_name: string
    provider: string
    endpoint: string
    protocol?: string
    connection_id?: string | null
    catalog_model_id?: string | null
    parameters?: Record<string, unknown>
    secret_ref?: { secret_id: string } | null
  }
}

export interface ModelConnectionSummary {
  connection_id: string
  tenant_id: string
  name: string
  provider_kind: string
  protocol: string
  endpoint: string
  secret_ref: { secret_id: string; scope: string; provider: string } | null
  catalog_mode: 'REMOTE' | 'MANUAL'
  status: 'ACTIVE' | 'DISABLED'
  version: number
}

export interface ModelCatalogSummary {
  connection_id: string
  tenant_id: string
  model_id: string
  display_name: string
  capabilities: Record<string, boolean | string | number>
  context_window: number | null
  catalog_source: 'REMOTE' | 'MANUAL' | 'BACKFILL'
  status: 'ACTIVE' | 'DISABLED'
  last_seen_at: string | null
}

export interface ModelTestRecord {
  test_id: string
  tenant_id: string
  connection_id: string
  route_id: string | null
  model_id: string | null
  test_kind: 'CONNECTION' | 'MODEL'
  state: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'UNKNOWN'
  started_at: string | null
  finished_at: string | null
  latency_ms: number | null
  provider_request_id: string | null
  input_tokens: number | null
  output_tokens: number | null
  total_tokens: number | null
  usage_status: 'EXACT' | 'ESTIMATED' | 'UNAVAILABLE' | null
  error_category: string | null
  created_at: string
  updated_at: string
}

/** 部署列表和状态转换返回的部署及其固定版本摘要。 */
export interface DeploymentSummary {
  id: string
  tenant_id: string
  employee_id: string
  version: number
  status: 'ACTIVE' | 'DISABLED' | 'PENDING_CONFIGURATION'
  runtime_config_version: number | null
  version_summary: {
    version: number
    status: string
    skill_count: number
    tool_count: number
  }
}

export interface TeamMemberSummary {
  member_id: string
  employee_id: string
  employee_version: number
  deployment_id: string
  role: 'MEMBER' | 'ROUTER' | 'FINALIZER'
  engine_name: string
  model_route_id: string | null
  capabilities: string[]
  max_concurrency: number
  status: string
}

export interface TeamVersionSummary {
  team_id: string
  version: number
  name: string
  status: string
  orchestration_mode: string
  approval_mode: string
  max_concurrency?: number
  delivery_policy?: 'CONFIRM' | 'ATTACHMENTS' | 'MANUAL'
  router_member_id: string | null
  finalizer_member_id: string | null
  members: TeamMemberSummary[]
}

export interface TeamPermissions {
  can_manage: boolean
  can_operate: boolean
}

export interface ConversationMessageSummary {
  id: string
  conversation_id: string
  sender_id: string
  sender_name?: string | null
  team_member_id?: string | null
  source: 'user' | 'agent' | 'system' | 'channel'
  text: string
  routing_depth: number
  created_at: string | null
}

export interface OrchestrationTaskSummary {
  task_id: string
  client_key: string
  title: string
  status: string
  assigned_member_id: string | null
  assignment_source: string | null
  attempt: number
  error_code: string | null
  required_capabilities?: string[]
  engine_name?: string | null
  worker_pool?: string | null
  output_ref?: string | null
  started_at?: string | null
  finished_at?: string | null
  phase?: string | null
  depends_on?: string[]
  latest_attempt?: {
    attempt_no: number
    status: string
    worker_id: string | null
    fencing_token: number
    run_id: string | null
    member_id?: string | null
    error_code: string | null
    worker_pool?: string | null
    trace_id?: string | null
    current_phase?: string | null
  } | null
}

export interface OrchestrationEventSummary {
  event_id: string
  orchestration_id: string
  task_id: string | null
  attempt_id: string | null
  event_type: string
  actor_type: string
  sequence: number
  created_at: string
  payload: Record<string, unknown>
}

export interface TeamArtifactSummary {
  artifact_id: string
  conversation_id: string
  orchestration_id: string | null
  task_id: string | null
  run_id: string | null
  filename: string
  mime_type: string
  size_bytes: number
  content_sha256: string
  source_engine: string | null
  visibility: string
  status: string
  created_at: string
}

export interface WorkerPoolSummary {
  engine_name: string
  healthy: boolean
  queue_depth: number
  active_workers: number
  worker_count?: number
  max_concurrency: number
}

export interface EngineProviderSummary {
  engine_name: string
  display_name: string
  supported_model_protocols: string[]
  capabilities: Record<string, boolean>
  execution_mode: 'SIMULATION' | 'NATIVE'
}

export interface RuntimeDefaultBinding {
  binding_id: string
  scope_type: 'user' | 'tenant' | 'platform'
  scope_id: string
  profile_id?: string
  profile_version?: number
  route_id?: string
  status: string
}

export interface RuntimeStrategyDefaultBinding extends RuntimeDefaultBinding {
  runtime_options: RuntimeOptions
}

export interface EffectiveEngineProfileSummary {
  profile_id: string
  version: number
  engine_name: string
  tool_policy: string[]
  context_policy: string
  workspace_profile_id: string | null
  workspace_profile_version: number | null
  sandbox_profile_id: string | null
  sandbox_profile_version: number | null
  approval_policy: string
  runtime_policy_supported?: boolean
  unsupported_runtime_fields?: string[]
  status: string
}

export interface EffectiveModelRouteSummary {
  route_id: string
  route_version: number
  alias: string
  model_name: string
  provider: string
  protocol: string
  status: string
}

export interface DeploymentRuntimeConfigRevision {
  config_version: number
  mode: 'INHERIT' | 'OVERRIDE'
  execution_profile_id: string | null
  execution_profile_version: number | null
  model_route_id: string | null
  workspace_profile_id: string | null
  workspace_profile_version: number | null
  sandbox_profile_id: string | null
  sandbox_profile_version: number | null
  execution_isolation_policy: ExecutionIsolationPolicy | null
  approval_policy: Record<string, unknown>
  runtime_options: Record<string, unknown>
  created_by: string | null
}

export interface DeploymentRuntimeConfigRecord {
  deployment_id: string
  deployment_status: DeploymentSummary['status']
  runtime_config_version: number | null
  revision: DeploymentRuntimeConfigRevision | null
  effective_execution_isolation_policy: ExecutionIsolationPolicy
  execution_isolation_policy_source: 'DEPLOYMENT_OVERRIDE' | 'TENANT_DEFAULT' | 'PLATFORM_DEFAULT'
  tenant_execution_isolation_policy_version: number | null
}

export interface ExecutionIsolationPolicy {
  version?: number
  mode: 'AUTO_CAPABILITY' | 'TRUSTED_WORKER' | 'SANDBOX_REQUIRED'
  reuse_scope: 'PER_USER' | 'PER_CONVERSATION' | 'PER_RUN'
  provider_kind: 'AUTO' | 'DOCKER' | 'KUBERNETES' | 'CUBESANDBOX' | 'FAKE'
  runtime_class: string
  trusted_capabilities: string[]
  max_active_sandboxes_per_user: number
  max_active_sandboxes_per_tenant: number
  idle_ttl_seconds: number
  cpu_limit_millis: number
  memory_limit_mb: number
  max_execution_seconds: number
  network_policy: string
}

export interface SandboxProviderOption {
  provider_kind: string
  runtime_class: string
  status: 'available' | 'draining' | 'unavailable'
  reason: string
  capabilities: {
    persistent_workspace_mount: boolean
    network_policy: boolean
    resource_limits: boolean
    supports_reuse: boolean
    runtime_execution: boolean
    supported_network_policies: string[]
  }
}

export interface ConversationWorkspaceSummary {
  conversation_id: string
  enabled: boolean
  workspace_id?: string
  workspace_profile_id?: string
  workspace_profile_version?: number
  status?: string
  quota_bytes?: number
  used_bytes?: number
  quota_files?: number
  file_operations?: string[]
  items?: WorkspaceFileSummary[]
}

export interface WorkspaceFileSummary {
  file_id: string
  relative_path: string
  filename: string
  mime_type: string
  size_bytes: number
  content_sha256: string
  artifact_id?: string | null
  source_run_id?: string | null
  state: 'ACTIVE' | 'DELETED' | string
  deleted_at?: string | null
  delete_expires_at?: string | null
}

export interface ConversationArtifactSummary {
  artifact_id: string
  filename: string
  mime_type: string
  size_bytes: number
  content_sha256: string
  run_id: string | null
  status: 'SCANNING' | 'READY' | 'FAILED' | string
  visibility: string
  created_at: string
}

export interface WorkspaceProfilePolicy {
  workspace_profile_id: string
  version: number
  mode: string
  files: boolean
  file_operations: string[]
  allowed_extensions: string[]
  max_file_bytes: number
  max_files: number
  max_total_bytes: number
  delete_recovery_days: number
}

export interface AuditEvent {
  event_id: string
  actor_type: string
  actor_user_id: string | null
  event_type: string
  resource_type: string | null
  resource_id: string | null
  payload: Record<string, unknown>
  created_at: string
}

export interface HubResourceSummary {
  hub_resource_id: string
  resource_type: 'DIGITAL_EMPLOYEE' | 'SKILL' | 'TOOL'
  name: string
  description: string
  publisher_name: string
  visibility: 'PLATFORM' | 'RESTRICTED'
  latest_version: number
  available_modes: ('COPY' | 'REFERENCE')[]
  is_publisher?: boolean
}

export interface HubResourceDetail extends HubResourceSummary {
  version: number
  manifest_sha256: string
  dependency_count: number
}

export interface HubImport {
  import_id: string
  hub_resource_id: string
  hub_version: number
  mode: 'COPY' | 'REFERENCE'
  local_resource_type: string
  local_resource_id: string
  local_resource_version: number
  manifest_sha256: string
  status: string
  runtime_configuration_required: boolean
  next_action: 'CONFIGURE_DEPLOYMENT_RUNTIME' | null
}

export interface HubGrant {
  grant_id: string
  hub_resource_id: string
  hub_version: number
  recipient_tenant_id: string
  copy_allowed: boolean
  reference_allowed: boolean
  expires_at: string | null
  status: string
  created_by: string
}

export interface HubManifest {
  hub_resource_id: string
  version: number
  manifest_sha256: string
  manifest: {
    resource: { type: string; name: string; version: number }
    content: Record<string, unknown>
    dependencies: { sequence_no: number; type: string; resource_id: string; version: number; required: boolean }[]
    requires_recipient_credentials: boolean
  }
}

export interface SkillFileSummary {
  path: string
  mime_type: string
  size_bytes: number
  sha256: string
  virtual?: boolean
}

export interface SkillFileTree {
  skill_id: string
  version: number
  content_format: 'INLINE' | 'FILE_PACKAGE'
  entry_path: string | null
  file_manifest_sha256: string | null
  status: string
  read_only: boolean
  source_mode?: 'LOCAL' | 'REFERENCE'
  fork_allowed?: boolean
  files: SkillFileSummary[]
}

export interface SkillZipPreview {
  staging_id: string
  skill_id: string
  version: number
  strategy: 'replace' | 'merge'
  archive_sha256: string
  base_manifest_sha256: string | null
  manifest_sha256: string
  entry_path: string
  file_count: number
  expires_in_seconds: number
  files: SkillFileSummary[]
  diff: { added: string[]; updated: string[]; removed: string[] }
}

interface ErrorBody {
  code?: string
  message?: string
  details?: Record<string, unknown>
}

async function request<T>(
  path: string,
  fakeUser = DEFAULT_FAKE_USER,
  init: RequestInit = {},
): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('X-Fake-User', fakeUser)
  if (typeof init.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(path, { ...init, headers })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as ErrorBody
    throw new ApiError(
      body.message ?? `请求失败（HTTP ${response.status}）`,
      response.status,
      body.code ?? `HTTP_${response.status}`,
      body.details,
    )
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

async function requestBlob(path: string, fakeUser = DEFAULT_FAKE_USER): Promise<Blob> {
  const response = await fetch(path, { headers: { 'X-Fake-User': fakeUser } })
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as ErrorBody
    throw new ApiError(body.message ?? `请求失败（HTTP ${response.status}）`, response.status, body.code ?? `HTTP_${response.status}`, body.details)
  }
  return response.blob()
}

function queryString(values: object): string {
  const params = new URLSearchParams()
  Object.entries(values as Record<string, string | number | undefined | null>).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') params.set(key, String(value))
  })
  const serialized = params.toString()
  return serialized ? `?${serialized}` : ''
}

function jsonBody(value: unknown): string {
  return JSON.stringify(value)
}

export interface EmployeeListQuery {
  keyword?: string
  status?: string
  limit?: number
  cursor?: string | null
}

export async function listDigitalEmployees(
  query: EmployeeListQuery = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<DigitalEmployeeSummary>> {
  return request(`/api/v1/digital-employees${queryString(query)}`, fakeUser)
}

export async function getDigitalEmployee(id: string, fakeUser = DEFAULT_FAKE_USER): Promise<DigitalEmployeeDetail> {
  return request(`/api/v1/digital-employees/${encodeURIComponent(id)}`, fakeUser)
}

export async function createDigitalEmployee(
  input: { name: string; role_name: string; description: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DigitalEmployeeSummary> {
  return request('/api/v1/digital-employees', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function patchDigitalEmployee(
  id: string,
  input: Partial<Pick<DigitalEmployeeSummary, 'name' | 'role_name' | 'description'>>,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DigitalEmployeeSummary> {
  return request(`/api/v1/digital-employees/${encodeURIComponent(id)}`, fakeUser, {
    method: 'PATCH',
    body: jsonBody(input),
  })
}

export async function archiveDigitalEmployee(id: string, fakeUser = DEFAULT_FAKE_USER): Promise<DigitalEmployeeSummary> {
  return request(`/api/v1/digital-employees/${encodeURIComponent(id)}/archive`, fakeUser, {
    method: 'POST',
  })
}

export interface EmployeeVersionQuery {
  status?: string
  limit?: number
  cursor?: string | null
}

export async function listEmployeeVersions(
  employeeId: string,
  query: EmployeeVersionQuery = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<EmployeeVersion>> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions${queryString(query)}`,
    fakeUser,
  )
}

export async function getEmployeeVersion(
  employeeId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}`,
    fakeUser,
  )
}

export async function forkEmployeeVersion(
  employeeId: string,
  sourceVersion: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${sourceVersion}/fork`,
    fakeUser,
    { method: 'POST' },
  )
}

/** 下线指定员工版本，已有部署保留其当前状态。 */
export async function deprecateEmployeeVersion(
  employeeId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}/deprecate`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function createEmployeeVersion(
  employeeId: string,
  input: {
    system_prompt: string
    skill_ids: string[]
    tool_ids?: string[]
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions`,
    fakeUser,
    { method: 'POST', body: jsonBody(input) },
  )
}

export async function updateEmployeeVersion(
  employeeId: string,
  version: number,
  input: {
    system_prompt: string
    skill_version_refs: { resource_id: string; version: number }[]
    tool_version_refs: { resource_id: string; version: number }[]
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}`,
    fakeUser,
    { method: 'PUT', body: jsonBody(input) },
  )
}

export async function replaceEmployeeSkillBindings(
  employeeId: string,
  version: number,
  skillVersionRefs: { resource_id: string; version: number }[],
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}/skill-bindings`,
    fakeUser,
    { method: 'PUT', body: jsonBody({ skill_version_refs: skillVersionRefs }) },
  )
}

export async function replaceEmployeeToolBindings(
  employeeId: string,
  version: number,
  toolVersionRefs: { resource_id: string; version: number }[],
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}/tool-bindings`,
    fakeUser,
    { method: 'PUT', body: jsonBody({ tool_version_refs: toolVersionRefs }) },
  )
}

export async function publishEmployeeVersion(
  employeeId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<EmployeeVersion> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}/publish`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function testEmployeeVersion(
  employeeId: string,
  version: number,
  prompt: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{
  status: string
  result: string
  usage: { input_tokens: number; output_tokens: number; total_tokens: number; source: string; estimated: boolean }
  events: { event_type: string; span_type: string }[]
}> {
  return request(
    `/api/v1/digital-employees/${encodeURIComponent(employeeId)}/versions/${version}/test`,
    fakeUser,
    { method: 'POST', body: jsonBody({ prompt }) },
  )
}

export async function listSkills(
  fakeUser = DEFAULT_FAKE_USER,
  includeVersions = false,
): Promise<Page<SkillSummary>> {
  return request(`/api/v1/skills${queryString({ include_versions: includeVersions ? 'true' : undefined })}`, fakeUser)
}

export async function createSkill(
  input: { name: string; skill_type: string; instruction: string; allowed_tool_ids?: string[] },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SkillSummary> {
  return request('/api/v1/skills', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function listTools(fakeUser = DEFAULT_FAKE_USER): Promise<Page<ToolSummary>> {
  return request('/api/v1/tools', fakeUser)
}

export async function createTool(
  input: { name: string; description?: string; input_schema?: Record<string, unknown>; protocol?: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ToolSummary> {
  return request('/api/v1/tools', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function updateTool(
  toolId: string,
  input: { name?: string; description?: string; input_schema?: Record<string, unknown> },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ToolSummary> {
  return request(`/api/v1/tools/${encodeURIComponent(toolId)}`, fakeUser, {
    method: 'PATCH',
    body: jsonBody(input),
  })
}

export async function publishSkill(skillId: string, fakeUser = DEFAULT_FAKE_USER): Promise<SkillSummary> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/publish`, fakeUser, { method: 'POST' })
}

export async function forkSkillVersion(
  skillId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SkillSummary> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/fork`, fakeUser, {
    method: 'POST',
  })
}

export async function publishSkillVersion(
  skillId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SkillSummary> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/publish`, fakeUser, {
    method: 'POST',
  })
}

export async function publishTool(toolId: string, fakeUser = DEFAULT_FAKE_USER): Promise<ToolSummary> {
  return request(`/api/v1/tools/${encodeURIComponent(toolId)}/publish`, fakeUser, { method: 'POST' })
}

export async function listExecutionProfiles(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ExecutionProfileSummary>> {
  return request('/api/v1/execution-profiles', fakeUser)
}

export async function listExecutionProfileVersions(
  profileId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ExecutionProfileSummary>> {
  return request(`/api/v1/execution-profiles/${encodeURIComponent(profileId)}/versions`, fakeUser)
}

export async function createExecutionProfile(
  input: {
    engine_name: string
    approval_policy?: string
    workspace_profile_id?: string | null
    workspace_profile_version?: number | null
    sandbox_profile_id?: string | null
    sandbox_profile_version?: number | null
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ExecutionProfileSummary> {
  return request('/api/v1/execution-profiles', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function forkExecutionProfileVersion(
  profileId: string,
  sourceVersion: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ExecutionProfileSummary> {
  return request(
    `/api/v1/execution-profiles/${encodeURIComponent(profileId)}/versions/${sourceVersion}/fork`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function updateExecutionProfileDraft(
  profileId: string,
  version: number,
  input: {
    engine_name: string
    approval_policy: string
    workspace_profile_id: string | null
    workspace_profile_version: number | null
    sandbox_profile_id: string | null
    sandbox_profile_version: number | null
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ExecutionProfileSummary> {
  return request(
    `/api/v1/execution-profiles/${encodeURIComponent(profileId)}/versions/${version}`,
    fakeUser,
    { method: 'PUT', body: jsonBody(input) },
  )
}

export async function publishExecutionProfileVersion(
  profileId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ExecutionProfileSummary> {
  return request(
    `/api/v1/execution-profiles/${encodeURIComponent(profileId)}/versions/${version}/publish`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function listEngineProviders(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<EngineProviderSummary>> {
  return request('/api/v1/engine-providers', fakeUser)
}

export async function getEffectiveEngineProfileDefault(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null; profile: EffectiveEngineProfileSummary | null; source: string | null }> {
  return request('/api/v1/execution-profile-bindings/effective', fakeUser)
}

export async function getEngineProfileDefault(
  scope: 'user' | 'tenant',
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null }> {
  return request(`/api/v1/execution-profile-bindings/${scope}`, fakeUser)
}

export async function setEngineProfileDefault(
  scope: 'user' | 'tenant',
  profile: { profile_id: string | null; profile_version: number | null },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null }> {
  return request(`/api/v1/execution-profile-bindings/${scope}`, fakeUser, {
    method: 'PUT',
    body: jsonBody(profile),
  })
}

export async function getEffectiveModelRouteDefault(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null; route: EffectiveModelRouteSummary | null; source: string | null }> {
  return request('/api/v1/model-route-bindings/effective', fakeUser)
}

export async function getModelRouteDefault(
  scope: 'user' | 'tenant',
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null }> {
  return request(`/api/v1/model-route-bindings/${scope}`, fakeUser)
}

export async function setModelRouteDefault(
  scope: 'user' | 'tenant',
  routeId: string | null,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeDefaultBinding | null }> {
  return request(`/api/v1/model-route-bindings/${scope}`, fakeUser, {
    method: 'PUT',
    body: jsonBody({ route_id: routeId }),
  })
}

export async function getEffectiveRuntimeStrategyDefault(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeStrategyDefaultBinding | null; runtime_options: RuntimeOptions | null; source: string | null }> {
  return request('/api/v1/runtime-strategy-bindings/effective', fakeUser)
}

export async function getRuntimeStrategyDefault(
  scope: 'user' | 'tenant',
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeStrategyDefaultBinding | null }> {
  return request(`/api/v1/runtime-strategy-bindings/${scope}`, fakeUser)
}

export async function setRuntimeStrategyDefault(
  scope: 'user' | 'tenant',
  runtimeOptions: RuntimeOptions | null,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ binding: RuntimeStrategyDefaultBinding | null }> {
  return request(`/api/v1/runtime-strategy-bindings/${scope}`, fakeUser, {
    method: 'PUT',
    body: jsonBody({ runtime_options: runtimeOptions }),
  })
}

export async function listModelRoutes(fakeUser = DEFAULT_FAKE_USER): Promise<Page<ModelRouteSummary>> {
  return request('/api/v1/model-routes', fakeUser)
}

export async function listSelectableModelRoutes(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ModelRouteSummary>> {
  return request('/api/v1/model-routes/selectable', fakeUser)
}

export async function listModelConnections(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ModelConnectionSummary>> {
  return request('/api/v1/model-connections', fakeUser)
}

export async function createModelConnection(
  input: {
    name: string
    provider_kind: string
    protocol: string
    endpoint: string
    secret_id?: string
    catalog_mode: 'REMOTE' | 'MANUAL'
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelConnectionSummary> {
  return request('/api/v1/model-connections', fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function updateModelConnection(
  connectionId: string,
  input: Partial<{
    name: string
    provider_kind: string
    protocol: string
    endpoint: string
    secret_id: string | null
    catalog_mode: 'REMOTE' | 'MANUAL'
    status: 'ACTIVE' | 'DISABLED'
  }>,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelConnectionSummary> {
  return request(`/api/v1/model-connections/${encodeURIComponent(connectionId)}`, fakeUser, {
    method: 'PUT',
    body: jsonBody(input),
  })
}

export async function listConnectionModels(
  connectionId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ModelCatalogSummary>> {
  return request(
    `/api/v1/model-connections/${encodeURIComponent(connectionId)}/models`,
    fakeUser,
  )
}

export async function addManualModel(
  connectionId: string,
  input: {
    model_id: string
    display_name: string
    capabilities?: Record<string, unknown>
    context_window?: number
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelCatalogSummary> {
  return request(
    `/api/v1/model-connections/${encodeURIComponent(connectionId)}/models`,
    fakeUser,
    { method: 'POST', body: jsonBody(input) },
  )
}

export async function syncConnectionModels(
  connectionId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ test_id: string; state: ModelTestRecord['state'] }> {
  return request(
    `/api/v1/model-connections/${encodeURIComponent(connectionId)}/sync-models`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function queueConnectionTest(
  connectionId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ test_id: string; state: ModelTestRecord['state'] }> {
  return request(
    `/api/v1/model-connections/${encodeURIComponent(connectionId)}/tests`,
    fakeUser,
    { method: 'POST' },
  )
}

export async function queueModelRouteTest(
  routeId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ test_id: string; state: ModelTestRecord['state'] }> {
  return request(
    `/api/v1/model-routes/${encodeURIComponent(routeId)}/tests`,
    fakeUser,
    { method: 'POST', body: jsonBody({ confirmed_cost: true }) },
  )
}

export async function getModelTest(
  testId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelTestRecord> {
  return request(`/api/v1/model-tests/${encodeURIComponent(testId)}`, fakeUser)
}

export async function createModelRoute(
  input: {
    alias: string
    connection_id: string
    catalog_model_id: string
    model_name: string
    parameters?: Record<string, unknown>
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelRouteSummary> {
  return request('/api/v1/model-routes', fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function updateModelRoute(
  routeId: string,
  input: {
    expected_route_version: number
    alias?: string
    connection_id?: string
    catalog_model_id?: string
    model_name?: string
    parameters?: Record<string, unknown>
    pricing_snapshot_ref?: string | null
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelRouteSummary> {
  return request(`/api/v1/model-routes/${encodeURIComponent(routeId)}`, fakeUser, {
    method: 'PUT',
    body: jsonBody(input),
  })
}

export async function deleteModelRoute(
  routeId: string,
  expectedRouteVersion: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelRouteSummary> {
  const query = new URLSearchParams({ expected_route_version: String(expectedRouteVersion) })
  return request(
    `/api/v1/model-routes/${encodeURIComponent(routeId)}?${query.toString()}`,
    fakeUser,
    { method: 'DELETE' },
  )
}

export async function setModelRouteStatus(
  routeId: string,
  enabled: boolean,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ModelRouteSummary> {
  return request(
    `/api/v1/model-routes/${encodeURIComponent(routeId)}/${enabled ? 'enable' : 'disable'}`,
    fakeUser,
    { method: 'POST' },
  )
}

export interface DeploymentQuery {
  employee_id?: string
  status?: string
  limit?: number
  cursor?: string | null
}

export async function listDeployments(
  query: DeploymentQuery = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<DeploymentSummary>> {
  return request(`/api/v1/deployments${queryString(query)}`, fakeUser)
}

export async function getDeploymentRuntimeConfig(
  deploymentId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DeploymentRuntimeConfigRecord> {
  return request(
    `/api/v1/deployments/${encodeURIComponent(deploymentId)}/runtime-config`,
    fakeUser,
  )
}

export async function getSandboxProviders(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ items: SandboxProviderOption[] }> {
  return request('/api/v1/sandbox-providers', fakeUser)
}

export async function getTenantExecutionIsolationDefault(
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ policy_version: number | null; policy: ExecutionIsolationPolicy | null }> {
  return request('/api/v1/execution-isolation-policy/tenant', fakeUser)
}

export async function saveTenantExecutionIsolationDefault(
  expectedPolicyVersion: number | null,
  policy: ExecutionIsolationPolicy,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ policy_version: number; policy: ExecutionIsolationPolicy }> {
  return request('/api/v1/execution-isolation-policy/tenant', fakeUser, {
    method: 'PUT',
    body: jsonBody({ expected_policy_version: expectedPolicyVersion, policy }),
  })
}

export async function saveDeploymentRuntimeConfig(
  deploymentId: string,
  input: {
    expected_config_version: number | null
    mode: 'INHERIT' | 'OVERRIDE'
    execution_profile_id?: string | null
    execution_profile_version?: number | null
    model_route_id?: string | null
    workspace_profile_id?: string | null
    workspace_profile_version?: number | null
    execution_isolation_policy?: ExecutionIsolationPolicy | null
    runtime_options?: RuntimeOptions
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DeploymentRuntimeConfigRecord> {
  return request(
    `/api/v1/deployments/${encodeURIComponent(deploymentId)}/runtime-config`,
    fakeUser,
    { method: 'PUT', body: jsonBody(input) },
  )
}

export async function createDeploymentWorkspaceProfile(
  deploymentId: string,
  input: {
    files: boolean
    file_operations: string[]
    allowed_extensions: string[]
    max_file_bytes: number
    max_files: number
    max_total_bytes: number
    delete_recovery_days: number
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ workspace_profile_id: string; workspace_profile_version: number; deployment_id: string }> {
  return request(`/api/v1/deployments/${encodeURIComponent(deploymentId)}/workspace-profile`, fakeUser, {
    method: 'POST', body: jsonBody(input),
  })
}

export async function getWorkspaceProfileVersion(
  profileId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<WorkspaceProfilePolicy> {
  return request(`/api/v1/workspace-profiles/${encodeURIComponent(profileId)}/versions/${version}`, fakeUser)
}

export async function getConversationWorkspace(
  conversationId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ConversationWorkspaceSummary> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace`, fakeUser)
}

export async function listConversationWorkspaceFiles(
  conversationId: string,
  includeDeleted = false,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ conversation_id: string; workspace_status: string; items: WorkspaceFileSummary[] }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/workspace/files${includeDeleted ? '?include_deleted=true' : ''}`, fakeUser)
}

export async function listConversationArtifacts(
  conversationId: string,
  query: { cursor?: string | null; limit?: number } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ConversationArtifactSummary>> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/artifacts${queryString(query)}`, fakeUser)
}

export async function createDeployment(
  employeeId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DeploymentSummary> {
  return request('/api/v1/deployments', fakeUser, {
    method: 'POST',
    body: jsonBody({ employee_id: employeeId, version }),
  })
}

export async function rollbackDeployment(
  deploymentId: string,
  employeeId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<DeploymentSummary> {
  return request(`/api/v1/deployments/${encodeURIComponent(deploymentId)}/rollback`, fakeUser, {
    method: 'POST',
    body: jsonBody({ employee_id: employeeId, version }),
  })
}

/** 下线指定部署，停止接收新会话和新运行。 */
export async function disableDeployment(deploymentId: string, fakeUser = DEFAULT_FAKE_USER): Promise<DeploymentSummary> {
  return request(`/api/v1/deployments/${encodeURIComponent(deploymentId)}/disable`, fakeUser, { method: 'POST' })
}

/** 重新上线固定版本仍可用的部署。 */
export async function enableDeployment(deploymentId: string, fakeUser = DEFAULT_FAKE_USER): Promise<DeploymentSummary> {
  return request(`/api/v1/deployments/${encodeURIComponent(deploymentId)}/enable`, fakeUser, { method: 'POST' })
}

export interface AuditEventQuery {
  resource_type?: string
  resource_id?: string
  event_type?: string
  limit?: number
  cursor?: string | null
}

export async function listAuditEvents(
  query: AuditEventQuery = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<AuditEvent>> {
  return request(`/api/v1/audit-events${queryString(query)}`, fakeUser)
}

export async function listHubResources(
  query: { resource_type?: string; keyword?: string; mode?: string; scope?: 'DISCOVERABLE' | 'OWNED'; limit?: number } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<HubResourceSummary>> {
  return request(`/api/v1/hub/resources${queryString(query)}`, fakeUser)
}

export async function getAuthorizedHubManifest(
  hubId: string,
  version: number,
  mode: 'COPY' | 'REFERENCE',
  fakeUser = DEFAULT_FAKE_USER,
): Promise<HubManifest> {
  return request(
    `/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions/${version}/manifest${queryString({ mode })}`,
    fakeUser,
  )
}

export async function listHubGrants(
  hubId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<HubGrant>> {
  return request(`/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions/${version}/grants`, fakeUser)
}

export async function createHubGrant(
  hubId: string,
  version: number,
  input: {
    recipient_tenant_id: string
    copy_allowed: boolean
    reference_allowed: boolean
    expires_at?: string | null
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<HubGrant> {
  return request(`/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions/${version}/grants`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function revokeHubGrant(grantId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ grant_id: string; status: string }> {
  return request(`/api/v1/hub/grants/${encodeURIComponent(grantId)}`, fakeUser, { method: 'DELETE' })
}

export async function getHubResourceDetail(
  hubId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<HubResourceDetail> {
  return request(`/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions/${version}`, fakeUser)
}

export async function createHubPackage(
  input: { resource_type: string; source_resource_id: string; source_resource_version: number; visibility?: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request('/api/v1/hub/resources', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function createHubPackageVersion(
  hubId: string,
  input: { source_resource_id: string; source_resource_version: number },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(`/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function publishHubPackage(
  hubId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(`/api/v1/hub/resources/${encodeURIComponent(hubId)}/versions/${version}/publish`, fakeUser, {
    method: 'POST',
  })
}

export async function importHubResource(
  input: { hub_resource_id: string; hub_version: number; mode: 'COPY' | 'REFERENCE' },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<HubImport> {
  return request('/api/v1/hub/imports', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function listHubImports(
  query: { status?: string; resource_type?: string; limit?: number } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<HubImport>> {
  return request(`/api/v1/hub/imports${queryString(query)}`, fakeUser)
}

export async function upgradeHubImport(
  importId: string,
  hubVersion: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<HubImport> {
  return request(`/api/v1/hub/imports/${encodeURIComponent(importId)}/upgrade`, fakeUser, {
    method: 'POST',
    body: jsonBody({ hub_version: hubVersion }),
  })
}

export async function revokeHubImport(importId: string, fakeUser = DEFAULT_FAKE_USER): Promise<HubImport> {
  return request(`/api/v1/hub/imports/${encodeURIComponent(importId)}`, fakeUser, { method: 'DELETE' })
}

export async function getSkillFileTree(
  skillId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SkillFileTree> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files`, fakeUser)
}

export async function getSkillFileContent(
  skillId: string,
  version: number,
  path: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ path: string; mime_type: string; size_bytes: number; sha256: string | null; content_text: string | null; content_base64: string | null }> {
  return request(
    `/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files/content${queryString({ file_path: path })}`,
    fakeUser,
  )
}

export async function createSkillFile(
  skillId: string,
  version: number,
  input: { file_path: string; content_text?: string; content_base64?: string; mime_type?: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function updateSkillFile(
  skillId: string,
  version: number,
  input: { file_path: string; expected_sha256: string; content_text?: string; content_base64?: string; mime_type?: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files`, fakeUser, {
    method: 'PUT',
    body: jsonBody(input),
  })
}

export async function renameSkillFile(
  skillId: string,
  version: number,
  input: { file_path: string; new_file_path: string; expected_sha256: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(`/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files/rename`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function deleteSkillFile(
  skillId: string,
  version: number,
  filePath: string,
  expectedSha256: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(
    `/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files${queryString({ file_path: filePath, expected_sha256: expectedSha256 })}`,
    fakeUser,
    { method: 'DELETE' },
  )
}

export async function previewSkillZip(
  skillId: string,
  version: number,
  archive: Blob,
  strategy: 'replace' | 'merge',
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SkillZipPreview> {
  return request(
    `/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files/zip/preview${queryString({ strategy })}`,
    fakeUser,
    { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: archive },
  )
}

export async function commitSkillZip(
  skillId: string,
  version: number,
  stagingId: string,
  archive: Blob,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Record<string, unknown>> {
  return request(
    `/api/v1/skills/${encodeURIComponent(skillId)}/versions/${version}/files/zip/commit/${encodeURIComponent(stagingId)}`,
    fakeUser,
    { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: archive },
  )
}

export interface TraceSpan {
  id: string
  trace_id?: string
  parent_span_id?: string | null
  run_id?: string
  span_type: string
  status: string
  sequence: number
  attributes: Record<string, unknown>
}

export interface RunTrace {
  run: {
    id: string
    status: string
    result: string
    error_category?: string | null
    trace_id?: string
    snapshot: {
      employee_version: number
      employee_id?: string
      skill_ids: string[]
      tool_ids: string[]
      execution_profile_id?: string
      hub_resource_refs?: { hub_resource_id: string; hub_version: number; manifest_sha256: string; mode: string }[]
      skill_file_packages?: { skill_id: string; skill_version: number; entry_path: string; manifest_sha256: string; files: SkillFileSummary[] }[]
    }
  }
  spans: TraceSpan[]
  usage: {
    input_tokens: number
    output_tokens: number
    reasoning_tokens?: number
    total_tokens: number
    source: string
    estimated: boolean
  }
  runtime_reference?: {
    engine_name: string
    runtime_session_ref: string
    runtime_result_ref?: string | null
  } | null
}

export async function getRunTrace(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<RunTrace> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/trace`, fakeUser)
}

export type ReasoningPayloadStatus =
  | 'DISABLED'
  | 'CAPTURING'
  | 'AVAILABLE'
  | 'TRUNCATED'
  | 'UNAVAILABLE'
  | 'EXPIRED'
  | 'DELETED'

export interface ReasoningPolicy {
  enabled: boolean
  retention_days: number
  max_bytes: number
  redaction_version: string
  encryption_enabled: boolean
  can_view_reasoning: boolean
  can_manage_reasoning: boolean
}

export interface ReasoningSegment {
  sequence: number
  event_type: string
  text: string
  created_at?: string | null
}

export interface ReasoningPayload {
  run_id: string
  payload_id: string
  status: ReasoningPayloadStatus
  view: 'USER_SAFE' | 'ADMIN_DEBUG'
  engine_name?: string | null
  redaction_version: string
  size_bytes: number
  truncated: boolean
  retention_expires_at?: string | null
  content: ReasoningSegment[]
}

export interface OrchestrationReasoningItem {
  run_id: string
  task_id?: string | null
  role: string
  member_id?: string | null
  member_name: string
  task_title?: string | null
  reasoning_status: ReasoningPayloadStatus
}

export async function getReasoningPolicy(fakeUser = DEFAULT_FAKE_USER): Promise<ReasoningPolicy> {
  return request('/api/v1/runtime-debug/reasoning-policy', fakeUser)
}

export async function updateReasoningPolicy(
  input: Pick<ReasoningPolicy, 'enabled' | 'retention_days' | 'max_bytes' | 'redaction_version'>,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ReasoningPolicy> {
  return request('/api/v1/runtime-debug/reasoning-policy', fakeUser, {
    method: 'PUT',
    body: jsonBody(input),
  })
}

export async function getRunReasoning(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<ReasoningPayload> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/reasoning`, fakeUser)
}

export async function deleteRunReasoning(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ run_id: string; status: string }> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/reasoning`, fakeUser, { method: 'DELETE' })
}

export async function getOrchestrationReasoning(
  orchestrationId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ orchestration_id: string; conversation_id: string; items: OrchestrationReasoningItem[] }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/reasoning`, fakeUser)
}

export interface ConversationApiSummary {
  conversation_id: string
  title: string
  employee: { employee_id: string; employee_name: string }
  session_id: string
  last_message: { message_id: string; preview: string; source: string; created_at?: string } | null
  last_run: { run_id: string; status: string } | null
  pending_approval_count: number
  updated_at: string
}

export interface ConversationMessage {
  id: string
  conversation_id: string
  sender_id: string
  source: string
  text: string
  routing_depth?: number
  created_at?: string | null
}

export interface RunDetails {
  id: string
  session_id: string
  trace_id?: string
  status: string
  started_at?: string | null
  result: string
  result_ref?: string | null
  error_category?: string | null
  snapshot: {
    employee_id?: string
    employee_version: number
    skill_ids: string[]
    tool_ids: string[]
    execution_profile_id?: string
    execution_profile_version?: number
    engine_name?: string
    model_route_id?: string | null
    model_alias?: string | null
    runtime_config_version?: number | null
    workspace_profile_id?: string | null
    workspace_profile_version?: number | null
    workspace_file_operations?: string[]
    runtime_profile_source?: string | null
    runtime_model_route_source?: string | null
    runtime_options?: RuntimeOptions
    model_route_snapshot?: {
      route_id: string
      route_version: number
      route_alias: string
      provider_kind: string
      model_id: string
      protocol: string
    } | null
  }
}

export interface QueuedRunSummary {
  run_id: string
  status: 'QUEUED'
  session_id: string
  employee_id: string
  employee_name: string
  conversation_id: string | null
  conversation_title: string | null
  created_at: string
}

export interface QueuedRunPage {
  items: QueuedRunSummary[]
  next_cursor: string | null
  total: number
}

export interface ActiveRunSummary extends Omit<QueuedRunSummary, 'status'> {
  status: 'QUEUED' | 'STARTING' | 'RUNNING' | 'CANCELLING'
  requires_sandbox: boolean | null
  queued_wait_reason?: string | null
}

export interface ActiveRunPage {
  items: ActiveRunSummary[]
  next_cursor: string | null
  total: number
}

export interface RuntimeOptions {
  reasoning_mode?: 'OFF' | 'AUTO' | 'DEEP'
  reasoning_effort?: 'AUTO' | 'LOW' | 'MEDIUM' | 'HIGH'
  reasoning_budget_tokens?: number | null
  response_verbosity?: 'CONCISE' | 'STANDARD' | 'DETAILED'
  max_output_tokens?: number | null
  max_tool_steps?: number | null
  timeout_seconds?: number | null
}

export interface SessionDetails {
  id: string
  deployment_id: string
  employee_version: number
  trace_id: string
  runtime_session_ref?: string | null
  status: string
  execution_profile_id?: string | null
  execution_profile_version?: number | null
  engine_name?: string | null
  model_route_id?: string | null
  model_alias?: string | null
  runtime_config_version?: number | null
  runtime_profile_source?: string | null
  runtime_model_route_source?: string | null
  runtime_options?: RuntimeOptions
}

export interface ToolApprovalPreview {
  approval_id: string
  run_id: string
  session_id: string
  conversation_id: string
  requested_by: string
  tool_id: string
  tool_version: number
  mcp_server_profile_id: string
  mcp_server_profile_version: number
  preview: string
  preview_sha256: string
  expires_at: string
  state: string
}

/** 按员工和租户授权范围读取可恢复的对话摘要页。 */
export async function listConversations(
  employeeId: string,
  query: { cursor?: string | null; limit?: number } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ConversationApiSummary>> {
  return request(
    `/api/v1/conversations${queryString({ employee_id: employeeId, ...query })}`,
    fakeUser,
  )
}

export async function listTeams(fakeUser = DEFAULT_FAKE_USER): Promise<{ items: TeamVersionSummary[]; permissions?: TeamPermissions }> {
  return request('/api/v1/teams', fakeUser)
}

export async function createTeam(
  name: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ team_id: string; version: number; name: string; status: string }> {
  return request('/api/v1/teams', fakeUser, { method: 'POST', body: jsonBody({ name }) })
}

export async function addTeamMember(
  teamId: string,
  version: number,
  input: {
    member_id?: string
    employee_id: string
    employee_version: number
    deployment_id: string
    role: 'MEMBER' | 'ROUTER' | 'FINALIZER'
    engine_name: string
    capabilities: string[]
    model_route_id?: string | null
    max_concurrency?: number
  },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}/members`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export async function removeTeamMember(teamId: string, version: number, memberId: string, fakeUser = DEFAULT_FAKE_USER): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}/members/${encodeURIComponent(memberId)}`, fakeUser, { method: 'DELETE' })
}

export async function updateTeamPolicy(
  teamId: string,
  version: number,
  input: { orchestration_mode: 'USER' | 'ROUTER' | 'HYBRID'; approval_mode: 'CONFIRM' | 'AUTO' | 'MANUAL'; max_concurrency: number; delivery_policy: 'CONFIRM' | 'ATTACHMENTS' | 'MANUAL' },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}/policy`, fakeUser, { method: 'PUT', body: jsonBody(input) })
}

export async function updateTeamRoles(
  teamId: string,
  version: number,
  input: { router_member_id: string; finalizer_member_id: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}/roles`, fakeUser, { method: 'PUT', body: jsonBody(input) })
}

export async function forkTeamRevision(teamId: string, sourceVersion: number, fakeUser = DEFAULT_FAKE_USER): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${sourceVersion}/fork`, fakeUser, { method: 'POST' })
}

export async function publishTeam(teamId: string, version: number, fakeUser = DEFAULT_FAKE_USER): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}/publish`, fakeUser, { method: 'POST' })
}

export async function continueConversationAsTeam(
  conversationId: string,
  input: { team_id: string; team_version: number },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ id: string; source_conversation_id: string; conversation_mode: string; team_id: string; team_version: number }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/continue-as-team`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

export interface TeamConversationSummary {
  conversation_id: string
  title: string
  conversation_mode: string
  team_id: string
  team_version: number
  status: string
  updated_at: string
  last_message_preview?: string
}

export async function listTeamConversations(teamId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ items: TeamConversationSummary[] }> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/conversations`, fakeUser)
}

export async function createTeamConversation(
  input: { title: string; team_id: string; team_version: number },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ id: string; title: string; conversation_mode: string; team_id: string; team_version: number }> {
  return request('/api/v1/conversations/team', fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function createTeamOrchestration(
  conversationId: string,
  input: { team_id: string; team_version: number; idempotency_key: string; plan: Array<Record<string, unknown>> },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ orchestration_id: string; conversation_id: string; status: string; plan_revision: number }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/orchestrations`, fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function submitTeamTurn(
  conversationId: string,
  input: { text: string; idempotency_key: string; plan_intent?: 'ROUTER_PROPOSE' | 'USER_PLAN_EXECUTE' },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ orchestration_id: string; conversation_id: string; status: string; plan_revision: number; router_run_id: string; summary: string; task_count: number; created: boolean }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/team-turns`, fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function replanTeamOrchestration(
  orchestrationId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ orchestration_id: string; conversation_id: string; status: string; plan_revision: number; router_run_id: string; summary: string; task_count: number; created: boolean }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/replan`, fakeUser, { method: 'POST' })
}

export async function getConversationMessages(conversationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ items: ConversationMessageSummary[] }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`, fakeUser)
}

export async function listOrchestrationTasks(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ items: OrchestrationTaskSummary[]; next_cursor: string | null }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/tasks`, fakeUser)
}

export async function listOrchestrationEvents(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ items: OrchestrationEventSummary[] }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/events`, fakeUser)
}

export async function listOrchestrationArtifacts(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ items: TeamArtifactSummary[] }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/artifacts`, fakeUser)
}

export async function previewArtifact(artifactId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ artifact_id: string; filename: string; content: string }> {
  return request(`/api/v1/artifacts/${encodeURIComponent(artifactId)}/preview`, fakeUser)
}

export async function downloadArtifact(artifactId: string, fakeUser = DEFAULT_FAKE_USER): Promise<Blob> {
  return requestBlob(`/api/v1/artifacts/${encodeURIComponent(artifactId)}/download`, fakeUser)
}

export async function approveTeamPlan(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ orchestration_id: string; status: string }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/plan/approve`, fakeUser, { method: 'POST' })
}

export async function pauseTeamOrchestration(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ orchestration_id: string; status: string }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/pause`, fakeUser, { method: 'POST' })
}

export async function resumeTeamOrchestration(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ orchestration_id: string; status: string }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/resume`, fakeUser, { method: 'POST' })
}

export async function cancelTeamOrchestration(orchestrationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ orchestration_id: string; status: string }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/cancel`, fakeUser, { method: 'POST' })
}

export async function retryTeamTask(taskId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ task_id: string; status: string; attempt: number }> {
  return request(`/api/v1/orchestration-tasks/${encodeURIComponent(taskId)}/retry`, fakeUser, { method: 'POST' })
}

export async function assignTeamTask(taskId: string, memberId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ task_id: string; status: string; assigned_member_id: string; assignment_source: string }> {
  return request(`/api/v1/orchestration-tasks/${encodeURIComponent(taskId)}`, fakeUser, { method: 'PATCH', body: jsonBody({ member_id: memberId, source: 'USER' }) })
}

export async function cancelTeamTask(taskId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ task_id: string; status: string }> {
  return request(`/api/v1/orchestration-tasks/${encodeURIComponent(taskId)}/cancel`, fakeUser, { method: 'POST' })
}

export async function deliverTeamArtifacts(
  orchestrationId: string,
  input: { artifact_ids: string[]; channel_name: string; idempotency_key: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ items: Array<{ delivery_id: string; artifact_id: string; status: string }> }> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/deliver`, fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function bundleTeamArtifacts(
  orchestrationId: string,
  input: { artifact_ids: string[]; channel_name: string; idempotency_key: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<TeamArtifactSummary> {
  return request(`/api/v1/orchestrations/${encodeURIComponent(orchestrationId)}/bundle`, fakeUser, { method: 'POST', body: jsonBody(input) })
}

export async function getTeamActivity(conversationId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ conversation_id: string; items: Array<Record<string, unknown>> }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/team-activity`, fakeUser)
}

export async function getTeam(
  teamId: string,
  version: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<TeamVersionSummary> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/versions/${version}`, fakeUser)
}

export async function listTeamWorkerPools(
  teamId: string,
  fakeUser = DEFAULT_FAKE_USER,
  version?: number,
): Promise<{ team_id: string; items: WorkerPoolSummary[] }> {
  return request(`/api/v1/teams/${encodeURIComponent(teamId)}/worker-pools${queryString({ version })}`, fakeUser)
}

/** 为新工作台对话创建受租户约束的控制面对象。 */
export async function createConversation(
  input: { title: string; is_group: boolean },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ id: string; title: string; is_group: boolean; status: string }> {
  return request('/api/v1/conversations', fakeUser, { method: 'POST', body: jsonBody(input) })
}

/** 从选定的 ACTIVE 部署创建固定版本 Session。 */
export async function createSession(
  deploymentId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<SessionDetails> {
  return request('/api/v1/sessions', fakeUser, {
    method: 'POST',
    body: jsonBody({ deployment_id: deploymentId }),
  })
}

/** 将新 Session 绑定到新建对话中的一个员工。 */
export async function bindConversationAgent(
  conversationId: string,
  input: { employee_id: string; employee_name: string; session_id: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ employee_id: string; employee_name: string; session_id: string; status: string }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/bindings`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

/** 读取已授权 Conversation 的消息正文；API 会按参与者和租户校验。 */
export async function listConversationMessages(
  conversationId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<Page<ConversationMessage>> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/messages`, fakeUser)
}

/** 幂等提交 Conversation turn，API 立即返回 QUEUED Run 标识。 */
export async function submitConversationTurn(
  conversationId: string,
  input: { text: string; employee_id: string; idempotency_key: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ conversation_id: string; message_id: string; run_id: string; status: string; replayed: boolean }> {
  return request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/turns`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

/** 查询一个已授权 Run 的状态和创建时固定的资源快照。 */
export async function getRun(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<RunDetails> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}`, fakeUser)
}

/** 查询当前身份提交且仍在排队的单员工 Run；API 不返回任务正文。 */
export async function listQueuedRuns(
  input: { limit?: number; cursor?: string | null } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<QueuedRunPage> {
  const params = new URLSearchParams()
  if (input.limit !== undefined) params.set('limit', String(input.limit))
  if (input.cursor) params.set('cursor', input.cursor)
  const query = params.toString()
  const suffix = query ? `?${query}` : ''
  return request(`/api/v1/runs/queued${suffix}`, fakeUser)
}

/** 查询本人单员工活动任务，不返回消息或沙箱引用。 */
export async function listActiveRuns(
  input: { limit?: number; cursor?: string | null; group?: 'running' | 'queued' } = {},
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ActiveRunPage> {
  return request(`/api/v1/runs/active${queryString(input)}`, fakeUser)
}

/** 读取本人任务状态，不读取运行结果正文。 */
export async function getPersonalRunActivity(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ id: string; status: string }> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/activity`, fakeUser)
}

export interface PersonalSandboxUsage {
  used: number
  user_active_slots?: number
  user_slot_limit?: number
  slot_waiting_run_ids?: string[]
  idle: Array<{
    id: string
    scope_type: 'PER_USER' | 'PER_CONVERSATION' | 'PER_RUN'
    expires_at: string | null
    conversation: { id: string; title: string; employee_id: string } | null
  }>
  waiting: Array<{ run_id: string; used: number; limit: number; next_idle_expires_at: string | null }>
}

export interface PersonalSandboxConcurrency {
  max_concurrent_runs_per_user: number
  effective_limit: number
  provider_concurrency_enabled: boolean
}

/** 读取当前用户的个人并发偏好和 Provider 实际允许上限。 */
export async function getPersonalSandboxConcurrency(fakeUser = DEFAULT_FAKE_USER): Promise<PersonalSandboxConcurrency> {
  return request('/api/v1/runs/sandbox-concurrency', fakeUser)
}

/** 保存当前用户的并发偏好；服务端在 Provider 未验收时拒绝大于 1。 */
export async function setPersonalSandboxConcurrency(
  maxConcurrentRunsPerUser: number,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<PersonalSandboxConcurrency> {
  return request('/api/v1/runs/sandbox-concurrency', fakeUser, {
    method: 'PUT',
    body: jsonBody({ max_concurrent_runs_per_user: maxConcurrentRunsPerUser }),
  })
}

/** 查询本人空闲沙箱及指定排队任务的个人额度原因。 */
export async function getPersonalSandboxUsage(runIds: string[], fakeUser = DEFAULT_FAKE_USER): Promise<PersonalSandboxUsage> {
  const params = new URLSearchParams()
  runIds.forEach((id) => params.append('run_id', id))
  const query = params.toString()
  return request(`/api/v1/runs/sandbox-usage${query ? `?${query}` : ''}`, fakeUser)
}

/** 停止并销毁本人仍处于 IDLE 的沙箱实例。 */
export async function stopPersonalIdleSandbox(id: string, fakeUser = DEFAULT_FAKE_USER): Promise<{ sandbox_instance_id: string; status: string }> {
  return request(`/api/v1/runs/sandboxes/${encodeURIComponent(id)}/stop`, fakeUser, {
    method: 'POST',
    body: jsonBody({}),
  })
}

/** 请求取消本人提交的 Run；QUEUED 会直接取消，已领取则可能进入 CANCELLING。 */
export async function cancelRun(runId: string, fakeUser = DEFAULT_FAKE_USER): Promise<RunDetails> {
  return request(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, fakeUser, {
    method: 'POST',
    body: jsonBody({}),
  })
}

/** 读取审批预览；服务端仅向原 Run 提交者返回正文。 */
export async function getToolApproval(
  approvalId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<ToolApprovalPreview> {
  return request(`/api/v1/tool-approvals/${encodeURIComponent(approvalId)}`, fakeUser)
}

/** 确认并排队精确预览绑定的一次写操作。 */
export async function approveToolApproval(
  approvalId: string,
  input: { preview_sha256: string; idempotency_key: string },
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ approval_id: string; run_id: string; state: string; approved_by?: string; approved_at?: string }> {
  return request(`/api/v1/tool-approvals/${encodeURIComponent(approvalId)}/approve`, fakeUser, {
    method: 'POST',
    body: jsonBody(input),
  })
}

/** 拒绝当前一次性预览，不触发远端写调用。 */
export async function rejectToolApproval(
  approvalId: string,
  fakeUser = DEFAULT_FAKE_USER,
): Promise<{ approval_id: string; run_id: string; state: string; rejected_by?: string; finished_at?: string }> {
  return request(`/api/v1/tool-approvals/${encodeURIComponent(approvalId)}/reject`, fakeUser, {
    method: 'POST',
    body: jsonBody({}),
  })
}
