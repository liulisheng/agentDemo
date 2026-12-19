import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'

import { ConversationWorkbenchPage } from './ConversationWorkbenchPage'
import { MyTasksPage } from '../runs/MyTasksPage'

const { api, identity } = vi.hoisted(() => ({
  api: {
    listDeployments: vi.fn(),
    getDigitalEmployee: vi.fn(),
    listConversations: vi.fn(),
    listActiveRuns: vi.fn(),
    getPersonalRunActivity: vi.fn(),
    getPersonalSandboxConcurrency: vi.fn(),
    getPersonalSandboxUsage: vi.fn(),
    stopPersonalIdleSandbox: vi.fn(),
    setPersonalSandboxConcurrency: vi.fn(),
    cancelRun: vi.fn(),
    createSession: vi.fn(),
    createConversation: vi.fn(),
    bindConversationAgent: vi.fn(),
    listConversationMessages: vi.fn(),
    submitConversationTurn: vi.fn(),
    getRun: vi.fn(),
    getRunTrace: vi.fn(),
    getRunReasoning: vi.fn(),
    getReasoningPolicy: vi.fn(),
    updateReasoningPolicy: vi.fn(),
    deleteRunReasoning: vi.fn(),
    getToolApproval: vi.fn(),
    approveToolApproval: vi.fn(),
    rejectToolApproval: vi.fn(),
    getDeploymentRuntimeConfig: vi.fn(),
    getSandboxProviders: vi.fn(),
    saveDeploymentRuntimeConfig: vi.fn(),
    listExecutionProfiles: vi.fn(),
    listExecutionProfileVersions: vi.fn(),
    listSelectableModelRoutes: vi.fn(),
    listEngineProviders: vi.fn(),
    getEffectiveEngineProfileDefault: vi.fn(),
    getEffectiveModelRouteDefault: vi.fn(),
    getEffectiveRuntimeStrategyDefault: vi.fn(),
    getRuntimeStrategyDefault: vi.fn(),
    setRuntimeStrategyDefault: vi.fn(),
    listTeams: vi.fn(),
    continueConversationAsTeam: vi.fn(),
    getTeam: vi.fn(),
    listTeamWorkerPools: vi.fn(),
    getConversationWorkspace: vi.fn(),
    listConversationWorkspaceFiles: vi.fn(),
    listConversationArtifacts: vi.fn(),
    previewArtifact: vi.fn(),
    downloadArtifact: vi.fn(),
    getWorkspaceProfileVersion: vi.fn(),
    createDeploymentWorkspaceProfile: vi.fn(),
  },
  identity: { fakeUser: 'admin-local', roleName: '管理员' },
}))

vi.mock('../../api/client', () => api)
vi.mock('../management/TenantContext', () => ({
  useTenantContext: () => ({ fakeUser: identity.fakeUser, currentIdentity: { roleName: identity.roleName, label: `租户 A · ${identity.roleName}` } }),
}))

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  identity.fakeUser = 'admin-local'
  identity.roleName = '管理员'
  api.getReasoningPolicy.mockResolvedValue({ enabled: true, retention_days: 7, max_bytes: 2097152, redaction_version: 'USER_SAFE_V1', encryption_enabled: true, can_view_reasoning: true, can_manage_reasoning: true })
  api.getConversationWorkspace.mockResolvedValue({ conversation_id: 'conversation-1', enabled: true, workspace_id: 'workspace-1' })
  api.listConversationWorkspaceFiles.mockResolvedValue({ conversation_id: 'conversation-1', workspace_status: 'ACTIVE', items: [] })
  api.listConversationArtifacts.mockResolvedValue({ items: [], next_cursor: null })
  api.listActiveRuns.mockResolvedValue({ items: [], next_cursor: null, total: 0 })
  api.getPersonalRunActivity.mockResolvedValue({ id: 'run-queued-1', status: 'CANCELLED' })
  api.getPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 1, effective_limit: 1, provider_concurrency_enabled: false,
  })
  api.getPersonalSandboxUsage.mockResolvedValue({ used: 0, idle: [], waiting: [] })
  api.stopPersonalIdleSandbox.mockResolvedValue({ sandbox_instance_id: 'sandbox-idle-1', status: 'STOPPED' })
  api.setPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 1, effective_limit: 1, provider_concurrency_enabled: false,
  })
  api.cancelRun.mockResolvedValue({ id: 'run-queued-1', session_id: 'session-queued-1', status: 'cancelled', result: '', snapshot: { employee_version: 1, skill_ids: [], tool_ids: [] } })
  api.previewArtifact.mockResolvedValue({ artifact_id: 'artifact-1', filename: 'report.md', content: '预览内容' })
  api.downloadArtifact.mockResolvedValue(new Blob(['file']))
  api.getRunReasoning.mockResolvedValue({ run_id: 'run-1', payload_id: 'payload-1', status: 'AVAILABLE', view: 'ADMIN_DEBUG', engine_name: 'fake', redaction_version: 'USER_SAFE_V1', size_bytes: 24, truncated: false, retention_expires_at: '2026-12-05T00:00:00Z', content: [{ sequence: 1, event_type: 'reasoning/message', text: '正在分析用户请求。' }] })
  api.updateReasoningPolicy.mockResolvedValue({ enabled: true, retention_days: 7, max_bytes: 2097152, redaction_version: 'USER_SAFE_V1', encryption_enabled: true, can_view_reasoning: true, can_manage_reasoning: true })
  api.deleteRunReasoning.mockResolvedValue({ run_id: 'run-1', status: 'DELETED' })
})

function renderPage(page = <ConversationWorkbenchPage />) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...view, queryClient }
}

function baseApiState() {
  api.listDeployments.mockResolvedValue({
    items: [{ id: 'deploy-1', employee_id: 'employee-1', version: 3, status: 'ACTIVE', runtime_config_version: 1 }],
  })
  api.getDigitalEmployee.mockResolvedValue({ id: 'employee-1', name: '海豚调度数仓开发' })
  api.listConversations.mockResolvedValue({
    items: [{
      conversation_id: 'conversation-1',
      title: 'ODS 到 DWD 工作流',
      employee: { employee_id: 'employee-1', employee_name: '海豚调度数仓开发' },
      session_id: 'session-1',
      last_message: { message_id: 'message-1', preview: '继续生成工作流', source: 'USER' },
      last_run: { run_id: 'run-1', status: 'AWAITING_APPROVAL' },
      pending_approval_count: 1,
      updated_at: '2026-11-19T08:30:00Z',
    }],
    next_cursor: null,
  })
  api.listConversationMessages.mockResolvedValue({
    items: [{ id: 'message-1', sender_id: 'admin-local', source: 'user', text: '继续生成工作流' }],
  })
  api.getRun.mockResolvedValue({
    id: 'run-1',
    session_id: 'session-1',
    status: 'AWAITING_APPROVAL',
    result: '请检查工作流预览。',
    snapshot: {
      employee_id: 'employee-1',
      employee_version: 3,
      skill_ids: ['skill-1'],
      tool_ids: ['tool-read', 'tool-preview'],
      execution_profile_id: 'profile-1',
      execution_profile_version: 2,
      engine_name: 'deepseek_harness',
      model_route_id: 'route-1',
      runtime_config_version: 4,
      workspace_profile_id: 'ws-123',
      workspace_profile_version: 3,
      workspace_file_operations: ['read', 'create', 'edit'],
      runtime_profile_source: 'DEPLOYMENT_OVERRIDE',
      runtime_model_route_source: 'TENANT_DEFAULT',
      model_route_snapshot: { route_id: 'route-1', route_version: 3, route_alias: '数仓模型', provider_kind: 'deepseek', model_id: 'deepseek-chat', protocol: 'openai-chat-completions' },
    },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'AWAITING_APPROVAL' },
    spans: [{
      id: 'span-1',
      span_type: 'tool',
      status: 'awaiting_approval',
      sequence: 1,
      attributes: { tool_name: 'workflow_create', approval_ref: 'approval-1' },
    }],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  })
  api.getToolApproval.mockResolvedValue({
    approval_id: 'approval-1',
    run_id: 'run-1',
    requested_by: 'admin-local',
    preview: '将创建 2 节点 OFFLINE 工作流。',
    preview_sha256: 'a'.repeat(64),
    expires_at: '2026-11-19T09:00:00Z',
    state: 'PENDING',
  })
  api.getDeploymentRuntimeConfig.mockResolvedValue({ deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 1, revision: {
    config_version: 1, mode: 'INHERIT', execution_profile_id: null, execution_profile_version: null,
    model_route_id: null, workspace_profile_id: null, workspace_profile_version: null,
    sandbox_profile_id: null, sandbox_profile_version: null, execution_isolation_policy: null,
    approval_policy: {}, runtime_options: {}, created_by: 'admin-local',
  }, effective_execution_isolation_policy: {
    version: 1, mode: 'SANDBOX_REQUIRED', reuse_scope: 'PER_CONVERSATION', provider_kind: 'AUTO',
    runtime_class: 'default', trusted_capabilities: [], max_active_sandboxes_per_user: 1,
    max_active_sandboxes_per_tenant: 10, idle_ttl_seconds: 900, cpu_limit_millis: 1000,
    memory_limit_mb: 512, max_execution_seconds: 300, network_policy: 'default-deny',
  }, execution_isolation_policy_source: 'PLATFORM_DEFAULT', tenant_execution_isolation_policy_version: null })
  api.saveDeploymentRuntimeConfig.mockImplementation((_deploymentId: string, input: Record<string, unknown>) => Promise.resolve({
    deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 2,
    revision: { ...input, config_version: 2 },
  }))
  api.listExecutionProfiles.mockResolvedValue({ items: [{ id: 'profile-1', tenant_id: 'tenant-a', version: 1, engine_name: 'deepseek_harness', engine_available: true, model_alias: null, status: 'PUBLISHED' }] })
  api.listExecutionProfileVersions.mockResolvedValue({ items: [{ id: 'profile-1', tenant_id: 'tenant-a', version: 1, engine_name: 'deepseek_harness', engine_available: true, model_alias: null, status: 'PUBLISHED' }] })
  api.listSelectableModelRoutes.mockResolvedValue({ items: [{ route_id: 'route-1', tenant_id: 'tenant-a', alias: '数仓模型', status: 'ACTIVE', route_version: 1, profile: { model_name: 'deepseek-chat', protocol: 'openai-chat-completions' } }] })
  api.listEngineProviders.mockResolvedValue({ items: [{ engine_name: 'deepseek_harness', display_name: 'DeepSeek Harness', supported_model_protocols: ['openai-chat-completions'], capabilities: { reasoning: true, reasoning_effort: true, reasoning_budget: true, max_output_tokens: true }, execution_mode: 'SIMULATION' }] })
  api.getSandboxProviders.mockResolvedValue({ items: [
    { provider_kind: 'DOCKER', runtime_class: 'runc', status: 'unavailable', reason: 'Runtime 未接入', capabilities: { persistent_workspace_mount: true, network_policy: true, resource_limits: true, supports_reuse: true, runtime_execution: false, supported_network_policies: ['default-deny'] } },
    { provider_kind: 'DOCKER', runtime_class: 'runsc', status: 'unavailable', reason: 'gVisor 待验证', capabilities: { persistent_workspace_mount: true, network_policy: true, resource_limits: true, supports_reuse: true, runtime_execution: false, supported_network_policies: ['default-deny'] } },
    { provider_kind: 'KUBERNETES', runtime_class: 'runsc', status: 'unavailable', reason: 'Kubernetes 未部署', capabilities: { persistent_workspace_mount: false, network_policy: false, resource_limits: false, supports_reuse: false, runtime_execution: false, supported_network_policies: [] } },
    { provider_kind: 'CUBESANDBOX', runtime_class: 'cubesandbox-vm', status: 'unavailable', reason: '待评估', capabilities: { persistent_workspace_mount: false, network_policy: false, resource_limits: false, supports_reuse: false, runtime_execution: false, supported_network_policies: [] } },
  ] })
  api.getEffectiveEngineProfileDefault.mockResolvedValue({ binding: null, profile: null, source: null })
  api.getEffectiveModelRouteDefault.mockResolvedValue({ binding: null, route: null, source: null })
  api.getEffectiveRuntimeStrategyDefault.mockResolvedValue({ binding: null, runtime_options: { reasoning_mode: 'AUTO', reasoning_effort: 'AUTO', response_verbosity: 'STANDARD' }, source: 'SYSTEM_DEFAULT' })
  api.listTeams.mockResolvedValue({ items: [] })
  api.getTeam.mockResolvedValue({ items: [] })
  api.listTeamWorkerPools.mockResolvedValue({ items: [] })
}

test('shows only the caller idle sandbox and distinguishes sandbox quota from Worker waiting', async () => {
  baseApiState()
  api.listActiveRuns.mockImplementation(async ({ group }: { group: string }) => ({
    items: group === 'queued' ? [
      {
        run_id: 'run-wait-sandbox', status: 'QUEUED', session_id: 'session-wait-sandbox',
        employee_id: 'employee-1', employee_name: '数仓助手', conversation_id: 'conversation-wait-sandbox',
        conversation_title: '等待沙箱对话', created_at: '2026-12-19T10:00:00Z', requires_sandbox: true,
      },
      {
        run_id: 'run-wait-worker', status: 'QUEUED', session_id: 'session-wait-worker',
        employee_id: 'employee-1', employee_name: '只读助手', conversation_id: 'conversation-wait-worker',
        conversation_title: '等待 Worker 对话', created_at: '2026-12-19T10:01:00Z', requires_sandbox: false,
      },
    ] : [],
    next_cursor: null,
    total: group === 'queued' ? 2 : 0,
  }))
  api.getPersonalSandboxUsage.mockResolvedValue({
    used: 1,
    idle: [{
      id: 'sandbox-idle-1', scope_type: 'PER_CONVERSATION', expires_at: '2026-12-19T10:20:00Z',
      conversation: { id: 'conversation-recent', title: '最近使用对话', employee_id: 'employee-1' },
    }],
    waiting: [{ run_id: 'run-wait-sandbox', used: 1, limit: 1, next_idle_expires_at: '2026-12-19T10:20:00Z' }],
    user_active_slots: 0,
    user_slot_limit: 1,
    slot_waiting_run_ids: [],
  })

  renderPage(<MyTasksPage />)

  expect(await screen.findByText('个人占用 1 个。空闲保留的实例仍计入额度。')).toBeInTheDocument()
  expect(screen.getByText('最近使用对话')).toBeInTheDocument()
  expect(screen.getByText('复用范围：同一对话')).toBeInTheDocument()
  expect(screen.getByText(/预计空闲到期/)).toBeInTheDocument()
  expect(screen.getByText(/个人沙箱额度已满.*含空闲实例/)).toBeInTheDocument()
  expect(screen.getByText('等待沙箱额度')).toBeInTheDocument()
  expect(screen.getByText('等待 Worker · 无需沙箱')).toBeInTheDocument()
  expect(api.getPersonalSandboxUsage).toHaveBeenCalledWith(['run-wait-sandbox', 'run-wait-worker'], 'admin-local')
})

test('confirms stopping an idle sandbox and reports failed reclamation without releasing quota', async () => {
  baseApiState()
  api.getPersonalSandboxUsage.mockResolvedValue({
    used: 1,
    idle: [{ id: 'sandbox-idle-1', scope_type: 'PER_USER', expires_at: null, conversation: null }],
    waiting: [],
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  const stopSandboxButton = await screen.findByRole('button', { name: '停止沙箱' })
  stopSandboxButton.focus()
  await user.keyboard('{Enter}')
  expect(await screen.findByText('停止并回收这个空闲沙箱？')).toBeInTheDocument()
  expect(within(screen.getByRole('dialog')).getByText('最近使用对话未知')).toBeInTheDocument()
  const confirmStop = screen.getByRole('button', { name: '停止并回收' })
  confirmStop.focus()
  await user.keyboard('{Enter}')
  await waitFor(() => expect(api.stopPersonalIdleSandbox).toHaveBeenCalledWith('sandbox-idle-1', 'admin-local'))
  expect(await screen.findByText('空闲沙箱已停止并回收，个人额度已释放。')).toBeInTheDocument()

  api.stopPersonalIdleSandbox.mockRejectedValueOnce(new Error('provider unavailable'))
  // 第二个实例模拟回收失败；失败状态必须保留额度并提供后台重试反馈。
  api.getPersonalSandboxUsage.mockResolvedValueOnce({
    used: 1,
    idle: [{ id: 'sandbox-idle-2', scope_type: 'PER_CONVERSATION', expires_at: null, conversation: null }],
    waiting: [],
  })
  await user.click(await screen.findByRole('button', { name: '停止沙箱' }))
  await user.click(screen.getByRole('button', { name: '停止并回收' }))
  expect(await screen.findByText('沙箱未确认回收，额度仍保留；后台将重试回收。')).toBeInTheDocument()
})

test('shows the current user queue across conversations and confirms cancellation', async () => {
  baseApiState()
  const queuedRun = {
    run_id: 'run-queued-1',
    status: 'QUEUED' as const,
    session_id: 'session-queued-1',
    employee_id: 'employee-1',
    employee_name: '海豚调度数仓开发',
    conversation_id: 'conversation-queued-1',
    conversation_title: '工作流超时排查',
    created_at: new Date(Date.now() - 8.8 * 60_000).toISOString(),
  }
  let cancelled = false
  api.listActiveRuns.mockImplementation(async ({ group }: { group: string }) => ({
    items: cancelled || group === 'running' ? [] : [queuedRun],
    next_cursor: null,
    total: cancelled || group === 'running' ? 0 : 1,
  }))
  api.cancelRun.mockImplementation(async (runId: string) => {
    cancelled = true
    return {
      id: runId,
      session_id: queuedRun.session_id,
      status: 'CANCELLED',
      result: '',
      snapshot: { employee_version: 3, skill_ids: [], tool_ids: [] },
    }
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  expect(await screen.findByText('工作流超时排查')).toBeInTheDocument()
  expect(screen.getByText('排队中')).toBeInTheDocument()
  expect(screen.queryByText(/内部.*正文/)).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '取消排队' }))
  expect(await screen.findByText('取消这项排队任务？')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '确认取消' }))

  expect(api.cancelRun).toHaveBeenCalledWith('run-queued-1', 'admin-local')
  expect(await screen.findByText('任务已取消。')).toBeInTheDocument()
  expect(await screen.findByText('当前没有排队任务')).toBeInTheDocument()
})

test('shows a retryable queue error instead of an empty state', async () => {
  baseApiState()
  let failed = false
  api.listActiveRuns.mockImplementation(async ({ group }: { group: string }) => {
    if (group === 'queued' && !failed) {
      failed = true
      throw new Error('temporary queue failure')
    }
    return { items: [], next_cursor: null, total: 0 }
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  expect(await screen.findByText('任务列表读取失败，已有数据可能尚未更新。')).toBeInTheDocument()
  expect(screen.queryByText('当前没有排队任务')).not.toBeInTheDocument()

  await user.click(screen.getAllByRole('button', { name: /重\s*试/ })[0])
  expect(await screen.findByText('当前没有排队任务')).toBeInTheDocument()
})

test('shows slot usage and distinguishes slot waiting from Worker waiting', async () => {
  baseApiState()
  api.getPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 2, effective_limit: 2, provider_concurrency_enabled: true,
  })
  api.listActiveRuns.mockImplementation(async ({ group }: { group: string }) => ({
    items: group === 'running' ? [{
      run_id: 'run-slot-active', status: 'RUNNING', session_id: 'session-slot-active',
      employee_id: 'employee-1', employee_name: '海豚调度数仓开发', conversation_id: 'conversation-slot-active',
      conversation_title: '活动槽位对话', created_at: new Date().toISOString(), requires_sandbox: true,
    }] : [{
      run_id: 'run-slot-waiting', status: 'QUEUED', session_id: 'session-slot-waiting',
      employee_id: 'employee-1', employee_name: '海豚调度数仓开发', conversation_id: 'conversation-slot-waiting',
      conversation_title: '等待槽位对话', created_at: new Date().toISOString(), requires_sandbox: true,
      queued_wait_reason: 'SANDBOX_SLOT_LIMIT_REACHED',
    }],
    next_cursor: null,
    total: 1,
  }))
  api.getPersonalSandboxUsage.mockResolvedValue({
    used: 1, idle: [], waiting: [], user_active_slots: 1, user_slot_limit: 2,
    slot_waiting_run_ids: ['run-slot-waiting'],
  })

  renderPage(<MyTasksPage />)

  expect(await screen.findByText('当前生效上限 2。')).toBeInTheDocument()
  expect(await screen.findByText(/当前 Run 槽位 1 \/ 2/)).toBeInTheDocument()
  expect(await screen.findByText('等待用户并发槽位')).toBeInTheDocument()
  expect(screen.getByText('本人并发槽位已占满；当前 Run 保持排队，已有执行不会被中断。')).toBeInTheDocument()
})

test('keeps concurrency preference disabled until provider isolation is accepted', async () => {
  baseApiState()
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  const input = await screen.findByRole('spinbutton', { name: '期望并发 Run 槽位' })
  expect(input).toBeDisabled()
  expect(screen.getByRole('button', { name: '保存偏好' })).toBeDisabled()
  expect(api.setPersonalSandboxConcurrency).not.toHaveBeenCalled()
  await user.keyboard('{Tab}')
})

test('allows keyboard editing and saves a preference after provider isolation is accepted', async () => {
  baseApiState()
  api.getPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 1, effective_limit: 2, provider_concurrency_enabled: true,
  })
  api.setPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 2, effective_limit: 2, provider_concurrency_enabled: true,
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  const input = await screen.findByRole('spinbutton', { name: '期望并发 Run 槽位' })
  expect(input).toBeEnabled()
  input.focus()
  await user.keyboard('{ArrowUp}')
  await user.click(screen.getByRole('button', { name: '保存偏好' }))

  await waitFor(() => expect(api.setPersonalSandboxConcurrency).toHaveBeenCalledWith(2, 'admin-local'))
  expect(await screen.findByText('个人并发偏好已保存。')).toBeInTheDocument()
})

test('refreshes the effective slot summary immediately after saving a higher preference', async () => {
  baseApiState()
  api.getPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 1, effective_limit: 1, provider_concurrency_enabled: true,
  })
  api.setPersonalSandboxConcurrency.mockResolvedValue({
    max_concurrent_runs_per_user: 5, effective_limit: 2, provider_concurrency_enabled: true,
  })
  let usageReads = 0
  api.getPersonalSandboxUsage.mockImplementation(async () => {
    usageReads += 1
    return { used: 1, idle: [], waiting: [], user_active_slots: 0, user_slot_limit: usageReads === 1 ? 1 : 2 }
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  const input = await screen.findByRole('spinbutton', { name: '期望并发 Run 槽位' })
  await waitFor(() => expect(screen.getByText('当前 Run 槽位 0 / 1')).toBeInTheDocument())
  await user.clear(input)
  await user.type(input, '5')
  await user.click(screen.getByRole('button', { name: '保存偏好' }))

  await waitFor(() => expect(api.setPersonalSandboxConcurrency).toHaveBeenCalledWith(5, 'admin-local'))
  await waitFor(() => expect(screen.getByText('当前 Run 槽位 0 / 2')).toBeInTheDocument())
  expect(screen.getByText('当前生效上限 2。')).toBeInTheDocument()
  expect(usageReads).toBeGreaterThanOrEqual(2)

  const preferenceReads = api.getPersonalSandboxConcurrency.mock.calls.length
  await user.click(screen.getByRole('button', { name: /刷\s*新/ }))
  await waitFor(() => expect(api.getPersonalSandboxConcurrency).toHaveBeenCalledTimes(preferenceReads + 1))
})

test('loads a later queue page and explains the Worker claim cancellation race', async () => {
  baseApiState()
  const firstRun = {
    run_id: 'run-queue-page-1', status: 'QUEUED' as const, session_id: 'session-q1',
    employee_id: 'employee-1', employee_name: '海豚调度数仓开发', conversation_id: 'conversation-q1',
    conversation_title: '第一页对话', created_at: new Date(Date.now() - 3 * 60_000).toISOString(),
  }
  const secondRun = {
    ...firstRun, run_id: 'run-queue-page-2', session_id: 'session-q2', conversation_id: 'conversation-q2',
    conversation_title: '第二页对话', created_at: new Date(Date.now() - 1 * 60_000).toISOString(),
  }
  let firstRunClaimed = false
  api.listActiveRuns.mockImplementation(async ({ cursor, group }: { cursor?: string | null; group?: string }) => {
    if (group === 'running') return { items: [], next_cursor: null, total: 0 }
    if (firstRunClaimed && !cursor) return { items: [], next_cursor: null, total: 1 }
    return cursor
      ? { items: [secondRun], next_cursor: null, total: 2 }
      : { items: [firstRun], next_cursor: 'queue-cursor-2', total: 2 }
  })
  api.cancelRun.mockImplementation(async () => {
    firstRunClaimed = true
    return {
      id: 'run-queue-page-1', session_id: 'session-q1', status: 'CANCELLING', result: '',
      snapshot: { employee_version: 3, skill_ids: [], tool_ids: [] },
    }
  })
  const user = userEvent.setup()
  renderPage(<MyTasksPage />)

  expect(await screen.findByText('第一页对话')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '加载更多' }))
  expect(await screen.findByText('第二页对话')).toBeInTheDocument()
  expect(api.listActiveRuns).toHaveBeenCalledWith({ limit: 20, cursor: 'queue-cursor-2', group: 'queued' }, 'admin-local')

  await user.click(screen.getAllByRole('button', { name: '取消排队' })[0])
  await user.click(screen.getByRole('button', { name: '确认取消' }))
  expect(await screen.findByText('已请求停止，正在等待执行端确认。')).toBeInTheDocument()
})

test('loads tenant scoped Conversation, Run, Trace and exact Approval preview', async () => {
  baseApiState()
  const user = userEvent.setup()
  api.approveToolApproval.mockResolvedValue({ approval_id: 'approval-1', state: 'APPROVED' })

  renderPage()

  expect(await screen.findByText('ODS 到 DWD 工作流')).toBeInTheDocument()
  expect(screen.getByRole('region', { name: '对话消息与运行事件（可滚动）' })).toBeInTheDocument()
  expect(await screen.findByText('请检查工作流预览。')).toBeInTheDocument()
  expect(await screen.findByText('引擎 · deepseek_harness · Profile v2')).toBeInTheDocument()
  expect(screen.getByText('DEPLOYMENT_OVERRIDE · Deployment v4')).toBeInTheDocument()
  expect(screen.getByText(/模型 · 数仓模型/)).toBeInTheDocument()
  expect(screen.getByText('TENANT_DEFAULT')).toBeInTheDocument()
  expect(screen.getByText('ws-123 · v3')).toBeInTheDocument()
  expect(await screen.findByText('将创建 2 节点 OFFLINE 工作流。')).toBeInTheDocument()
  expect(api.listConversations).toHaveBeenCalledWith('employee-1', expect.any(Object), 'admin-local')
  expect(api.listConversationMessages).toHaveBeenCalledWith('conversation-1', 'admin-local')
  expect(api.getRun).toHaveBeenCalledWith('run-1', 'admin-local')
  expect(api.getRunTrace).toHaveBeenCalledWith('run-1', 'admin-local')
  expect(api.getToolApproval).toHaveBeenCalledWith('approval-1', 'admin-local')

  await user.click(screen.getByRole('button', { name: '确认此预览' }))
  expect(api.approveToolApproval).toHaveBeenCalledWith(
    'approval-1',
    { preview_sha256: 'a'.repeat(64), idempotency_key: expect.any(String) },
    'admin-local',
  )
})

test('summarizes useful tool progress, hides repeated model phases and preserves raw events in execution details', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'SUCCEEDED', result: '共找到 3 个项目。',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'SUCCEEDED' },
    spans: [
      { id: 'context-1', span_type: 'context', status: 'succeeded', sequence: 1, attributes: { event_type: 'context/assembled', created_at: '2026-12-13T13:35:53Z' } },
      { id: 'model-1', span_type: 'model', status: 'succeeded', sequence: 2, attributes: { event_type: 'step/end', created_at: '2026-12-13T13:36:00Z' } },
      { id: 'call-1', span_type: 'tool', status: 'succeeded', sequence: 3, attributes: { event_type: 'tool/call', call_id: 'call-a', tool_name: 'dolphinscheduler_projects_list', created_at: '2026-12-13T13:36:01Z' } },
      { id: 'result-1', span_type: 'tool', status: 'succeeded', sequence: 4, attributes: { event_type: 'tool/result', tool_call_id: 'call-a', tool_name: 'dolphinscheduler_projects_list', result_sha256: 'a'.repeat(64), created_at: '2026-12-13T13:36:02Z' } },
      { id: 'model-2', span_type: 'model', status: 'succeeded', sequence: 5, attributes: { event_type: 'step/end', created_at: '2026-12-13T13:36:03Z' } },
      { id: 'summary-1', span_type: 'result', status: 'succeeded', sequence: 6, attributes: { event_type: 'result/summary', created_at: '2026-12-13T13:36:04Z' } },
    ], usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, source: 'test', estimated: false },
  })
  const user = userEvent.setup()
  renderPage()

  expect(await screen.findByText('共找到 3 个项目。')).toBeInTheDocument()
  expect(screen.getByText('读取 DolphinScheduler 项目列表 · 已完成')).toBeInTheDocument()
  expect(screen.getAllByText('模型处理')[0]).not.toBeVisible()
  expect(screen.getByText(/工具结果 · 读取 DolphinScheduler 项目列表/)).not.toBeVisible()
  const details = screen.getByText('查看运行日志（5 条）')
  await user.click(details)
  expect(screen.getByText('重复 2 次')).toBeInTheDocument()
  expect(screen.getAllByText('模型处理').length).toBeGreaterThan(0)
  expect(screen.getByText(/工具结果 · 读取 DolphinScheduler 项目列表/)).toBeInTheDocument()
  expect(screen.getByText('结果已保存')).toBeInTheDocument()
  expect(screen.queryByText('a'.repeat(64))).not.toBeInTheDocument()
})

test('translates workspace lifecycle events into readable execution steps', async () => {
  baseApiState()
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'SUCCEEDED' },
    spans: [
      { id: 'workspace-ready', span_type: 'workspace', status: 'ready', sequence: 1, attributes: { created_at: '2026-12-13T13:35:53Z' } },
      { id: 'workspace-mounted', span_type: 'workspace', status: 'mounted', sequence: 2, attributes: { created_at: '2026-12-13T13:35:54Z' } },
      { id: 'workspace-collected', span_type: 'workspace', status: 'collected', sequence: 3, attributes: { created_at: '2026-12-13T13:36:05Z' } },
      { id: 'workspace-released', span_type: 'workspace', status: 'released', sequence: 4, attributes: { created_at: '2026-12-13T13:36:06Z' } },
      { id: 'collection-complete', span_type: 'runtime', status: 'succeeded', sequence: 5, attributes: { event_type: 'workspace_collection_completed', created_at: '2026-12-13T13:36:06Z' } },
    ],
    usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, source: 'test', estimated: false },
  })
  const user = userEvent.setup()
  renderPage()
  const details = await screen.findByText('查看运行日志（5 条）')
  await user.click(details)
  expect(screen.getByText('工作区已准备')).toBeInTheDocument()
  expect(screen.getByText('工作区已挂载')).toBeInTheDocument()
  expect(screen.getByText('文件已收集')).toBeInTheDocument()
  expect(screen.getByText('工作区租约已释放')).toBeInTheDocument()
  expect(screen.getByText('文件收集完成')).toBeInTheDocument()
})

test('keeps failed tool actions visible while the raw error event stays in execution details', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'FAILED', result: '',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'FAILED' },
    spans: [
      { id: 'call-failed', span_type: 'tool', status: 'failed', sequence: 1, attributes: { event_type: 'tool/call', call_id: 'call-failed-1', tool_name: 'dolphinscheduler_projects_list', created_at: '2026-12-13T13:36:01Z' } },
      { id: 'result-failed', span_type: 'tool', status: 'failed', sequence: 2, attributes: { event_type: 'tool/result', tool_call_id: 'call-failed-1', tool_name: 'dolphinscheduler_projects_list', is_error: true, result_sha256: 'b'.repeat(64), created_at: '2026-12-13T13:36:02Z' } },
    ], usage: { input_tokens: 1, output_tokens: 0, total_tokens: 1, source: 'test', estimated: false },
  })
  renderPage()

  const failureSummary = '读取 DolphinScheduler 项目列表执行失败；请展开执行详情查看脱敏摘要。'
  expect(await screen.findByText(failureSummary)).toBeVisible()
  expect(screen.getByText('查看运行日志（1 条）')).toBeInTheDocument()
  await userEvent.click(screen.getByText('查看运行日志（1 条）'))
  expect(screen.getByText('工具返回错误；原始结果正文已隐藏。')).toBeVisible()
  expect(screen.queryByText('b'.repeat(64))).not.toBeInTheDocument()
})

test('explains an unavailable sandbox even when the failed Run has no Trace spans', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'FAILED', result: '',
    error_category: 'SANDBOX_PROVIDER_UNAVAILABLE',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'FAILED' },
    spans: [],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  })

  renderPage()

  const failure = await screen.findByRole('alert')
  expect(failure).toHaveTextContent('沙箱执行环境当前不可用')
  expect(failure).toHaveTextContent('任务尚未执行')
  expect(failure).toHaveTextContent('没有回退到 Worker 宿主机')
  expect(failure).toHaveTextContent('联系管理员完成沙箱后端部署和验收')
  expect(screen.getByText('查看运行日志（0 条）')).toBeInTheDocument()
})

test.each([
  ['SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED', '当前沙箱不支持此任务需要的执行能力', '检查沙箱后端能力和员工运行策略'],
  ['ENGINE_CONFIGURATION_REQUIRED', '员工的模型运行配置暂不可用', '检查 Engine、ModelRoute 和凭据配置'],
  ['SANDBOX_RUNTIME_EXECUTION_FAILED', '沙箱内执行失败，未生成可用结果', '确认操作安全后再重新提交'],
])('maps %s to a safe explanation and next step', async (errorCategory, reason, nextStep) => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'FAILED', result: '', error_category: errorCategory,
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'FAILED' }, spans: [],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  })

  renderPage()

  const failure = await screen.findByRole('alert')
  expect(failure).toHaveTextContent(reason)
  expect(failure).toHaveTextContent(nextStep)
  expect(failure).not.toHaveTextContent(errorCategory)
})

test('uses a generic safe failure explanation for unknown categories or unavailable Run details', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'FAILED', result: '',
    error_category: 'RAW_EXCEPTION /Users/private/secret',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'FAILED' }, spans: [],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  })

  const first = renderPage()
  const failure = await screen.findByRole('alert')
  expect(failure).toHaveTextContent('本轮任务执行失败，当前没有可展示的详细原因。')
  expect(failure).toHaveTextContent('展开运行日志，或联系管理员排查。')
  expect(failure).not.toHaveTextContent('RAW_EXCEPTION')
  expect(failure).not.toHaveTextContent('/Users/private/secret')
  first.unmount()

  baseApiState()
  api.listConversations.mockResolvedValue({
    items: [{
      conversation_id: 'conversation-1', title: 'ODS 到 DWD 工作流',
      employee: { employee_id: 'employee-1', employee_name: '海豚调度数仓开发' },
      session_id: 'session-1', last_message: { message_id: 'message-1', preview: '继续生成工作流', source: 'USER' },
      last_run: { run_id: 'run-1', status: 'FAILED' }, pending_approval_count: 0,
      updated_at: '2026-11-19T08:30:00Z',
    }], next_cursor: null,
  })
  api.getRun.mockRejectedValue(new Error('sensitive host path'))
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'FAILED' }, spans: [],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  })

  renderPage()
  const pendingFailure = await screen.findByRole('alert')
  expect(pendingFailure).toHaveTextContent('本轮任务执行失败，当前没有可展示的详细原因。')
  expect(pendingFailure).not.toHaveTextContent('sensitive host path')
})

test.each(['SUCCEEDED', 'UNKNOWN'] as const)('does not show a failed-Run alert for %s Runs', async (status) => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status, result: status === 'SUCCEEDED' ? '完成' : '',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status }, spans: [],
    usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, source: 'test', estimated: false },
  })

  renderPage()

  if (status === 'SUCCEEDED') expect(await screen.findByText('完成')).toBeVisible()
  else expect((await screen.findAllByText('结果待对账')).length).toBeGreaterThan(0)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('does not turn a Markdown download href into a request when no READY Artifact matches', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'SUCCEEDED',
    result: '报告：[下载：report.md](https://attacker.example/file)',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.listConversationArtifacts.mockResolvedValue({ items: [
    { artifact_id: 'artifact-pending', filename: 'report.md', size_bytes: 12, status: 'SCANNING', created_at: '2026-12-01T00:00:00Z', run_id: 'run-1' },
  ], next_cursor: null })
  renderPage()
  expect(await screen.findByText('下载：report.md（文件尚未就绪或不可用）')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '下载：report.md' })).not.toBeInTheDocument()
  expect(api.downloadArtifact).not.toHaveBeenCalled()
})

test('shows workspace files and only enables preview for ready immutable artifacts', async () => {
  baseApiState()
  api.getRun.mockResolvedValue({
    id: 'run-1', session_id: 'session-1', status: 'SUCCEEDED',
    result: '文件已创建，您可以点击下载：[report.md](report.md)。',
    snapshot: { employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [], execution_profile_id: 'profile-1', execution_profile_version: 1, engine_name: 'deepseek_harness', runtime_options: {} },
  })
  api.listConversationWorkspaceFiles.mockResolvedValue({ conversation_id: 'conversation-1', workspace_status: 'ACTIVE', items: [
    { file_id: 'file-1', filename: 'report.md', relative_path: 'report.md', size_bytes: 512, state: 'ACTIVE', artifact_id: 'artifact-1' },
  ] })
  api.listConversationArtifacts.mockResolvedValue({ items: [
    { artifact_id: 'artifact-1', filename: 'report.md', size_bytes: 512, status: 'READY', created_at: '2026-12-01T00:00:00Z', run_id: 'run-1' },
    { artifact_id: 'artifact-2', filename: 'draft.csv', size_bytes: 0, status: 'SCANNING', created_at: '2026-12-01T00:01:00Z' },
  ], next_cursor: null })
  api.previewArtifact.mockResolvedValue({ artifact_id: 'artifact-1', filename: 'report.md', content: Array.from({ length: 160 }, (_, index) => `长文本第 ${index + 1} 行`).join('\n') })
  const user = userEvent.setup()
  renderPage()
  expect(await screen.findByRole('region', { name: '会话文件' })).toBeInTheDocument()
  expect(screen.getAllByText('report.md')).toHaveLength(1)
  await user.click(await screen.findByRole('button', { name: '下载：report.md' }))
  await waitFor(() => expect(api.downloadArtifact).toHaveBeenCalledWith('artifact-1', 'admin-local'))
  const history = screen.getByText('历史交付版本（1）')
  expect(history.closest('details')).not.toHaveAttribute('open')
  await user.click(history)
  expect(await screen.findByText('draft.csv')).toBeInTheDocument()
  expect(screen.getByText(/安全扫描中/)).toBeInTheDocument()
  const scanningRow = screen.getByText('draft.csv').closest('article')!
  expect(within(scanningRow).queryByRole('button', { name: '预览' })).not.toBeInTheDocument()
  const row = screen.getAllByText('report.md')[0].closest('article')!
  await user.click(within(row).getByRole('button', { name: '预览' }))
  const dialog = await screen.findByRole('dialog')
  expect(dialog.querySelector('pre')).toHaveTextContent('长文本第 160 行')
  expect(within(dialog).getByRole('button', { name: '下载' })).toBeInTheDocument()
  expect(api.previewArtifact).toHaveBeenCalledWith('artifact-1', 'admin-local')
  within(dialog).getByRole('button', { name: '关闭' }).focus()
  await user.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  await user.click(within(row).getByRole('button', { name: '下载' }))
  await waitFor(() => expect(api.downloadArtifact).toHaveBeenCalledWith('artifact-1', 'admin-local'))
})

test('retries a failed long Artifact preview inside the reading dialog', async () => {
  baseApiState()
  api.listConversationWorkspaceFiles.mockResolvedValue({ conversation_id: 'conversation-1', workspace_status: 'ACTIVE', items: [
    { file_id: 'file-1', filename: 'report.md', relative_path: 'report.md', size_bytes: 4096, state: 'ACTIVE', artifact_id: 'artifact-1' },
  ] })
  api.listConversationArtifacts.mockResolvedValue({ items: [
    { artifact_id: 'artifact-1', filename: 'report.md', size_bytes: 4096, status: 'READY', created_at: '2026-12-01T00:00:00Z' },
  ], next_cursor: null })
  api.previewArtifact.mockRejectedValue(new Error('temporary preview error'))
  const user = userEvent.setup()
  renderPage()
  const fileRow = (await screen.findByText('report.md')).closest('article')!
  await user.click(within(fileRow).getByRole('button', { name: '预览' }))
  const dialog = await screen.findByRole('dialog')
  expect(await within(dialog).findByText('Artifact 预览失败，请重试。', {}, { timeout: 5000 })).toBeInTheDocument()
  api.previewArtifact.mockResolvedValue({ artifact_id: 'artifact-1', filename: 'report.md', content: '长文预览已恢复。' })
  await user.click(within(dialog).getByRole('button', { name: '重试' }))
  expect(await within(await screen.findByRole('dialog')).findByText('长文预览已恢复。')).toBeInTheDocument()
})

test('sends a restore request through the employee for a tombstoned session file', async () => {
  baseApiState()
  const user = userEvent.setup()
  api.getConversationWorkspace.mockResolvedValue({ conversation_id: 'conversation-1', enabled: true, file_operations: ['read', 'create', 'edit'] })
  api.listConversationWorkspaceFiles.mockResolvedValue({ conversation_id: 'conversation-1', workspace_status: 'ACTIVE', items: [
    { file_id: 'file-deleted', filename: 'draft.md', relative_path: 'draft.md', size_bytes: 128, state: 'TOMBSTONED', delete_expires_at: '2026-12-20T00:00:00Z' },
  ] })
  api.submitConversationTurn.mockResolvedValue({ conversation_id: 'conversation-1', message_id: 'message-2', run_id: 'run-2', status: 'QUEUED' })
  renderPage()
  const row = await screen.findByText('draft.md')
  expect(screen.getByText('已删除，可在恢复期内恢复')).toBeInTheDocument()
  await user.click(within(row.closest('article')!).getByRole('button', { name: '请员工恢复' }))
  await waitFor(() => expect(api.submitConversationTurn).toHaveBeenCalledWith('conversation-1', expect.objectContaining({
    text: '请在当前会话工作区恢复文件：draft.md', employee_id: 'employee-1',
  }), 'admin-local'))
})

test('lets a tenant admin configure session workspace policy and pins it to the next Deployment revision', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.createDeploymentWorkspaceProfile.mockResolvedValue({ workspace_profile_id: 'ws-123', workspace_profile_version: 2, deployment_id: 'deploy-1' })
  renderPage()
  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  await user.click(await screen.findByRole('checkbox', { name: '启用' }))
  expect(screen.getByText('删除权限仅作用于当前会话工作区')).toBeInTheDocument()
  await user.click(screen.getByRole('checkbox', { name: '删除（可恢复）' }))
  await user.click(screen.getByRole('button', { name: '保存配置' }))
  await waitFor(() => expect(api.createDeploymentWorkspaceProfile).toHaveBeenCalledWith('deploy-1', expect.objectContaining({
    files: true, file_operations: ['read', 'create', 'edit', 'delete'], delete_recovery_days: 7,
  }), 'admin-local'))
  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalledWith('deploy-1', expect.objectContaining({
    workspace_profile_id: 'ws-123', workspace_profile_version: 2,
  }), 'admin-local'))
})

test('keeps the Deployment workspace policy read only for a tenant member', async () => {
  baseApiState()
  identity.roleName = '成员'
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  expect(await screen.findByText('只读运行配置')).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: '启用' })).toBeDisabled()
  const isolationSource = screen.getByRole('group', { name: '执行隔离策略来源' })
  expect(within(isolationSource).getByRole('radio', { name: '覆盖员工策略' })).toBeDisabled()
  expect(screen.getByText(/必须使用沙箱 ·/)).toBeInTheDocument()
  expect(screen.queryByRole('radio', { name: '必须使用沙箱' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '保存配置' })).not.toBeInTheDocument()
})

test('Deployment override can select capability-based isolation', async () => {
  baseApiState()
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  await user.click(screen.getByRole('radio', { name: '覆盖员工策略' }))
  const autoMode = screen.getByRole('radio', { name: '按能力自动选择' })
  autoMode.focus()
  await user.keyboard(' ')
  expect(screen.getByText('服务端根据已解析能力选择隔离')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '保存配置' }))

  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalledWith(
    'deploy-1',
    expect.objectContaining({
      execution_isolation_policy: expect.objectContaining({ mode: 'AUTO_CAPABILITY' }),
    }),
    'admin-local',
  ))
})

test('rejects an invalid workspace extension policy before creating a profile', async () => {
  baseApiState()
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  await user.click(await screen.findByRole('checkbox', { name: '启用' }))
  await user.clear(screen.getByRole('textbox', { name: '允许的扩展名' }))
  await user.type(screen.getByRole('textbox', { name: '允许的扩展名' }), '../secret')
  await user.click(screen.getByRole('button', { name: '保存配置' }))
  expect(await screen.findByText('文件扩展名请使用逗号分隔的 .md、.csv 等后缀。')).toBeInTheDocument()
  expect(api.createDeploymentWorkspaceProfile).not.toHaveBeenCalled()
})

test('loads later Artifact pages inside the independently scrollable list', async () => {
  baseApiState()
  api.listConversationArtifacts
    .mockResolvedValueOnce({ items: [{ artifact_id: 'artifact-1', filename: 'one.md', size_bytes: 10, status: 'READY', created_at: '2026-12-01T00:00:00Z' }], next_cursor: 'next' })
    .mockResolvedValueOnce({ items: [{ artifact_id: 'artifact-2', filename: 'two.md', size_bytes: 20, status: 'READY', created_at: '2026-12-02T00:00:00Z' }], next_cursor: null })
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByText('历史交付版本（1）'))
  expect(await screen.findByText('one.md')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '加载更多版本' }))
  expect(await screen.findByText('two.md')).toBeInTheDocument()
  expect(api.listConversationArtifacts).toHaveBeenCalledWith('conversation-1', { cursor: 'next', limit: 50 }, 'admin-local')
})

test('shows a participant reasoning chain and lets an admin manage the encrypted retention policy', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.getReasoningPolicy.mockResolvedValueOnce({ enabled: false, retention_days: 7, max_bytes: 2097152, redaction_version: 'USER_SAFE_V1', encryption_enabled: true, can_view_reasoning: true, can_manage_reasoning: true })
  api.getRunTrace.mockResolvedValue({
    run: { id: 'run-1', status: 'SUCCEEDED' },
    spans: [
      { id: 'context-1', span_type: 'context', status: 'succeeded', sequence: 1, attributes: { created_at: '2026-11-28T09:59:59Z' } },
      { id: 'reasoning-1', span_type: 'runtime', status: 'succeeded', sequence: 2, attributes: { event_type: 'reasoning_started', created_at: '2026-11-28T10:00:00Z' } },
      { id: 'result-1', span_type: 'result', status: 'succeeded', sequence: 3, attributes: { created_at: '2026-11-28T10:00:01Z' } },
    ],
    usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, source: 'test', estimated: false },
  })
  renderPage()

  const detailSummary = await screen.findByText('查看运行日志（3 条）')
  expect(screen.getByText('上下文已准备')).not.toBeVisible()
  expect(screen.getByText('结果已保存')).not.toBeVisible()
  expect(api.getRunReasoning).not.toHaveBeenCalled()
  await user.click(detailSummary)
  expect(screen.getByText('上下文已准备')).toBeInTheDocument()
  expect(screen.getByText('结果已保存')).toBeInTheDocument()
  await user.click(await screen.findByRole('button', { name: '查看思考链' }))
  expect(await screen.findByText('正在分析用户请求。')).toBeInTheDocument()
  expect(api.getRunReasoning).toHaveBeenCalledWith('run-1', 'admin-local')

  await user.click(screen.getByRole('button', { name: '思考链策略' }))
  const dialog = screen.getByRole('dialog', { name: '原始思考策略' })
  await user.click(within(dialog).getByRole('checkbox', { name: '保存新 Run 的原始思考' }))
  await user.click(within(dialog).getByRole('button', { name: '保存策略' }))
  expect(within(dialog).getByText(/可能保存敏感的模型推理内容/)).toBeInTheDocument()
  await user.click(within(dialog).getByRole('button', { name: '确认开启' }))
  expect(api.updateReasoningPolicy).toHaveBeenCalledWith(expect.objectContaining({ enabled: true }), 'admin-local')
})

test('hides the Approval preview and decisions when the Run requester is another user', async () => {
  baseApiState()
  api.getToolApproval.mockResolvedValue({
    approval_id: 'approval-1', run_id: 'run-1', requested_by: 'member-local',
    preview: '同租户其他用户的预览正文', preview_sha256: 'b'.repeat(64),
    expires_at: '2026-11-19T09:00:00Z', state: 'PENDING',
  })

  renderPage()

  await screen.findByText('请检查工作流预览。')
  await waitFor(() => expect(api.getToolApproval).toHaveBeenCalledWith('approval-1', 'admin-local'))
  expect(screen.queryByText('同租户其他用户的预览正文')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '确认此预览' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '拒绝此预览' })).not.toBeInTheDocument()
})

test('rejects an Approval through the current requester identity', async () => {
  baseApiState()
  api.rejectToolApproval.mockResolvedValue({ approval_id: 'approval-1', state: 'REJECTED' })
  const user = userEvent.setup()
  renderPage()

  await screen.findByText('将创建 2 节点 OFFLINE 工作流。')
  await user.click(await screen.findByRole('button', { name: '拒绝此预览' }))
  expect(api.rejectToolApproval).toHaveBeenCalledWith('approval-1', 'admin-local')
})

test('submits a turn with an idempotency key and disables duplicate submission while pending', async () => {
  baseApiState()
  let finishSubmission: ((value: { conversation_id: string; message_id: string; run_id: string; status: string }) => void) | undefined
  api.submitConversationTurn.mockImplementation(() => new Promise((resolve) => { finishSubmission = resolve }))
  renderPage()

  const input = await screen.findByLabelText('提交任务')
  fireEvent.change(input, { target: { value: '生成订单明细表' } })
  const submit = screen.getByRole('button', { name: '提交任务' })
  await userEvent.click(submit)

  await waitFor(() => expect(api.submitConversationTurn).toHaveBeenCalledOnce())
  expect(api.submitConversationTurn).toHaveBeenCalledWith(
    'conversation-1',
    { text: '生成订单明细表', employee_id: 'employee-1', idempotency_key: expect.any(String) },
    'admin-local',
  )
  expect(screen.getByRole('button', { name: '提交中…' })).toBeDisabled()
  finishSubmission?.({ conversation_id: 'conversation-1', message_id: 'message-2', run_id: 'run-2', status: 'QUEUED' })
})

test('keeps the first assistant answer visible after a second turn completes', async () => {
  baseApiState()
  let secondTurn = false
  api.listConversationMessages.mockImplementation(() => Promise.resolve({
    items: secondTurn
      ? [
          { id: 'message-1', sender_id: 'admin-local', source: 'user', text: '列出当前项目' },
          { id: 'message-2', sender_id: 'admin-local', source: 'user', text: '继续生成工作流预览' },
        ]
      : [{ id: 'message-1', sender_id: 'admin-local', source: 'user', text: '列出当前项目' }],
  }))
  api.getRun.mockImplementation((runId: string) => Promise.resolve({
    id: runId,
    session_id: 'session-1',
    status: secondTurn ? 'SUCCEEDED' : 'SUCCEEDED',
    result: runId === 'run-1' ? '第一轮回答：已找到 AgentDemo Acceptance 项目。' : '第二轮回答：已生成离线预览。',
    snapshot: {
      employee_id: 'employee-1', employee_version: 3, skill_ids: [], tool_ids: [],
      execution_profile_id: 'profile-1', execution_profile_version: 1,
      engine_name: 'deepseek_harness', model_route_id: 'route-1', runtime_config_version: 1,
      runtime_profile_source: 'DEPLOYMENT_DEFAULT', runtime_model_route_source: 'TENANT_DEFAULT',
      model_route_snapshot: null,
    },
  }))
  api.getRunTrace.mockImplementation((runId: string) => Promise.resolve({
    run: { id: runId, status: 'SUCCEEDED' }, spans: [],
    usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0, source: 'test', estimated: true },
  }))
  api.submitConversationTurn.mockImplementation(async () => {
    secondTurn = true
    api.listConversations.mockResolvedValue({
      items: [{
        conversation_id: 'conversation-1',
        title: 'ODS 到 DWD 工作流',
        employee: { employee_id: 'employee-1', employee_name: '海豚调度数仓开发' },
        session_id: 'session-1',
        last_message: { message_id: 'message-2', preview: '继续生成工作流预览', source: 'USER' },
        last_run: { run_id: 'run-2', status: 'SUCCEEDED' },
        pending_approval_count: 0,
        updated_at: '2026-11-19T08:31:00Z',
      }],
      next_cursor: null,
    })
    return { conversation_id: 'conversation-1', message_id: 'message-2', run_id: 'run-2', status: 'QUEUED' }
  })

  renderPage()

  expect(await screen.findByText('第一轮回答：已找到 AgentDemo Acceptance 项目。')).toBeInTheDocument()
  const input = screen.getByLabelText('提交任务')
  fireEvent.change(input, { target: { value: '继续生成工作流预览' } })
  await userEvent.click(screen.getByRole('button', { name: '提交任务' }))

  expect(await screen.findByText('第二轮回答：已生成离线预览。')).toBeInTheDocument()
  expect(screen.getByText('第一轮回答：已找到 AgentDemo Acceptance 项目。')).toBeInTheDocument()
})

test('refreshes the session file and artifact lists when a Run finishes', async () => {
  baseApiState()
  api.getRun.mockImplementation((runId: string) => Promise.resolve({
    id: runId,
    session_id: 'session-1',
    status: runId === 'run-2' ? 'SUCCEEDED' : 'AWAITING_APPROVAL',
    result: runId === 'run-2' ? '已生成文件。' : '请检查工作流预览。',
    snapshot: {
      employee_id: 'employee-1', employee_version: 3, skill_ids: ['skill-1'], tool_ids: [],
      execution_profile_id: 'profile-1', execution_profile_version: 2, engine_name: 'deepseek_harness',
      runtime_options: {},
    },
  }))
  api.submitConversationTurn.mockResolvedValue({ conversation_id: 'conversation-1', message_id: 'message-2', run_id: 'run-2', status: 'QUEUED' })
  const user = userEvent.setup()
  renderPage()
  const input = await screen.findByLabelText('提交任务')
  fireEvent.change(input, { target: { value: '生成一个文件' } })
  await user.click(screen.getByRole('button', { name: '提交任务' }))
  await waitFor(() => expect(api.submitConversationTurn).toHaveBeenCalled())
  await waitFor(() => expect(api.listConversationWorkspaceFiles.mock.calls.length).toBeGreaterThan(1))
  expect(api.listConversationArtifacts.mock.calls.length).toBeGreaterThan(1)
  expect(api.getConversationWorkspace.mock.calls.length).toBeGreaterThan(1)
})

test('creates a new conversation from the selected active employee deployment', async () => {
  baseApiState()
  api.listConversations.mockResolvedValueOnce({ items: [], next_cursor: null })
  api.listConversationMessages.mockImplementation((conversationId: string) => Promise.resolve({
    items: conversationId === 'conversation-new' ? [] : [{
      id: 'message-1', sender_id: 'admin-local', source: 'user', text: '继续生成工作流',
    }],
  }))
  api.createSession.mockResolvedValue({ id: 'session-new', deployment_id: 'deploy-1' })
  api.createConversation.mockResolvedValue({ id: 'conversation-new', title: '新对话', is_group: false, status: 'ACTIVE' })
  api.bindConversationAgent.mockResolvedValue({ employee_id: 'employee-1', session_id: 'session-new', status: 'ACTIVE' })
  renderPage()

  await screen.findByText('还没有工作对话')
  await userEvent.click(screen.getByRole('button', { name: /新对话/ }))

  await waitFor(() => expect(api.bindConversationAgent).toHaveBeenCalledWith(
    'conversation-new',
    { employee_id: 'employee-1', employee_name: '海豚调度数仓开发', session_id: 'session-new' },
    'admin-local',
  ))
  expect(api.createSession).toHaveBeenCalledWith('deploy-1', 'admin-local')
  expect(api.createConversation).toHaveBeenCalledWith(expect.objectContaining({ title: expect.any(String) }), 'admin-local')
  expect(await screen.findByText('从这里继续与员工协作。提交任务后，查询、预览和运行状态会按顺序出现。')).toBeInTheDocument()
})

test('exposes pending Deployment configuration and saves a model-only override', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.listDeployments.mockResolvedValue({
    items: [{ id: 'deploy-pending', employee_id: 'employee-1', version: 3, status: 'PENDING_CONFIGURATION', runtime_config_version: null }],
  })
  api.listConversations.mockResolvedValue({ items: [], next_cursor: null })
  api.getDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-pending', deployment_status: 'PENDING_CONFIGURATION', runtime_config_version: null, revision: null,
  })
  api.saveDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-pending', deployment_status: 'ACTIVE', runtime_config_version: 1, revision: { mode: 'OVERRIDE', model_route_id: 'route-1' },
  })
  renderPage()

  expect(await screen.findByText('运行环境待设置')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '运行配置' }))
  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '设置员工覆盖' }))
  await user.selectOptions(screen.getByRole('combobox', { name: '模型（ModelRoute）' }), 'route-1')
  expect(screen.getByRole('button', { name: '设置员工覆盖' })).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getAllByText('数仓模型 · deepseek-chat').length).toBeGreaterThan(0)
  expect(screen.getByRole('button', { name: '保存配置' })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: '保存配置' }))

  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalledWith(
    'deploy-pending',
    {
      expected_config_version: null,
      mode: 'OVERRIDE',
      execution_profile_id: null,
      execution_profile_version: null,
      model_route_id: 'route-1',
      workspace_profile_id: null,
      workspace_profile_version: null,
      execution_isolation_policy: null,
    },
    'admin-local',
  ))
})

test('saves the strategy revision and starts a new conversation from the panel', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.listConversations.mockResolvedValue({ items: [], next_cursor: null })
  api.getDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 1,
    revision: { config_version: 1, mode: 'INHERIT', runtime_options: {} },
  })
  api.saveDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 2,
    revision: { mode: 'OVERRIDE', runtime_options: { reasoning_mode: 'DEEP' } },
  })
  api.createSession.mockResolvedValue({ id: 'session-new', deployment_id: 'deploy-1' })
  api.createConversation.mockResolvedValue({ id: 'conversation-new', title: '新对话', is_group: false, status: 'ACTIVE' })
  api.bindConversationAgent.mockResolvedValue({ employee_id: 'employee-1', session_id: 'session-new', status: 'ACTIVE' })

  renderPage()
  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  await user.click(await screen.findByRole('button', { name: '设置员工覆盖' }))
  await user.selectOptions(screen.getByRole('combobox', { name: '思考模式' }), 'DEEP')
  await user.click(screen.getByRole('button', { name: '保存并新建对话' }))

  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalled())
  await waitFor(() => expect(api.bindConversationAgent).toHaveBeenCalledWith(
    'conversation-new',
    { employee_id: 'employee-1', employee_name: '海豚调度数仓开发', session_id: 'session-new' },
    'admin-local',
  ))
  expect(api.createSession).toHaveBeenCalledWith('deploy-1', 'admin-local')
})

test('clears old field overrides when switching a Deployment revision to inherit', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.getDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 2, revision: {
      config_version: 2, mode: 'OVERRIDE', execution_profile_id: 'profile-1', execution_profile_version: 1,
      model_route_id: 'route-1', workspace_profile_id: null, workspace_profile_version: null,
      sandbox_profile_id: null, sandbox_profile_version: null, approval_policy: {}, runtime_options: {}, created_by: 'admin-local',
    },
  })
  renderPage()

  await screen.findByText('ODS 到 DWD 工作流')
  await user.click(screen.getByRole('button', { name: '运行配置' }))
  await user.click(await screen.findByRole('button', { name: '全部继承默认' }))
  expect(screen.getByText(/引擎来源：/)).toBeInTheDocument()
  expect(screen.getByText(/模型来源：/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '保存配置' }))

  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalledWith(
    'deploy-1',
    {
      expected_config_version: 2,
      mode: 'INHERIT',
      execution_profile_id: null,
      execution_profile_version: null,
      model_route_id: null,
      workspace_profile_id: null,
      workspace_profile_version: null,
      execution_isolation_policy: null,
    },
    'admin-local',
  ))
})

test('configures the trusted Worker allowlist and warns about per-user sandbox reuse', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.listConversations.mockResolvedValue({ items: [], next_cursor: null })
  api.getDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-1',
    deployment_status: 'ACTIVE',
    runtime_config_version: 1,
    revision: {
      config_version: 1, mode: 'INHERIT', execution_profile_id: null, execution_profile_version: null,
      model_route_id: null, workspace_profile_id: null, workspace_profile_version: null,
      sandbox_profile_id: null, sandbox_profile_version: null, execution_isolation_policy: null,
      approval_policy: {}, runtime_options: {}, created_by: 'admin-local',
    },
    effective_execution_isolation_policy: {
      version: 1, mode: 'TRUSTED_WORKER', reuse_scope: 'PER_CONVERSATION', provider_kind: 'AUTO',
      runtime_class: 'default', trusted_capabilities: ['workflow.status.read'],
      max_active_sandboxes_per_user: 1, max_active_sandboxes_per_tenant: 10,
      idle_ttl_seconds: 900, cpu_limit_millis: 1000, memory_limit_mb: 512,
      max_execution_seconds: 300, network_policy: 'default-deny',
    },
    execution_isolation_policy_source: 'TENANT_DEFAULT',
    tenant_execution_isolation_policy_version: 1,
  })
  renderPage()

  await user.click(await screen.findByRole('button', { name: '运行配置' }))
  const isolationSource = screen.getByRole('group', { name: '执行隔离策略来源' })
  await user.click(within(isolationSource).getByRole('radio', { name: '覆盖员工策略' }))

  await user.click(screen.getByRole('radio', { name: '受信 Worker' }))
  expect(await screen.findByText('允许的受信能力')).toBeInTheDocument()
  expect(screen.getByText(/任意代码、命令、用户文件、MCP/)).toBeInTheDocument()
  const workflowRead = screen.getByRole('checkbox', { name: '工作流运行状态查询' })
  expect(workflowRead).toBeChecked()

  await user.click(screen.getByRole('radio', { name: '必须使用沙箱' }))
  await user.click(screen.getByRole('radio', { name: '同一用户复用' }))
  expect(await screen.findByText('同一用户的不同 Conversation 会共享沙箱运行状态')).toBeInTheDocument()
  expect(screen.getByText(/当前没有通过验收的真实沙箱执行后端/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: '保存配置' }))
  await waitFor(() => expect(api.saveDeploymentRuntimeConfig).toHaveBeenCalledWith(
    'deploy-1',
    expect.objectContaining({
      execution_isolation_policy: expect.objectContaining({
        mode: 'SANDBOX_REQUIRED',
        reuse_scope: 'PER_USER',
        provider_kind: 'AUTO',
        max_active_sandboxes_per_user: 1,
        idle_ttl_seconds: 900,
      }),
    }),
    'admin-local',
  ))
}, 15000)

test('warns before saving away a legacy approval policy migration field', async () => {
  const user = userEvent.setup()
  baseApiState()
  api.getDeploymentRuntimeConfig.mockResolvedValue({
    deployment_id: 'deploy-1', deployment_status: 'ACTIVE', runtime_config_version: 2, revision: {
      config_version: 2, mode: 'OVERRIDE', execution_profile_id: 'profile-1', execution_profile_version: 1,
      model_route_id: 'route-1', workspace_profile_id: null, workspace_profile_version: null,
      sandbox_profile_id: null, sandbox_profile_version: null,
      approval_policy: { name: 'required-for-write' }, runtime_options: {}, created_by: 'admin-local',
    },
  })
  renderPage()

  await screen.findByText('ODS 到 DWD 工作流')
  await user.click(screen.getByRole('button', { name: '运行配置' }))
  expect(await screen.findByText('当前修订包含未接入 Worker 的环境扩展字段')).toBeInTheDocument()
  expect(screen.getByText(/保存本表单会在下一修订中清除这些字段/)).toBeInTheDocument()
})

test('tells an existing conversation that it keeps its pinned runtime snapshot', async () => {
  const user = userEvent.setup()
  baseApiState()
  renderPage()

  await screen.findByText('ODS 到 DWD 工作流')
  await user.click(screen.getByRole('button', { name: '运行配置' }))
  await user.click(await screen.findByRole('button', { name: '保存配置' }))

  expect(await screen.findByText('运行配置已更新；当前对话仍使用旧 Session 快照。点击“新对话”后使用新配置。')).toBeInTheDocument()
})

test('switching tenant changes query scope and removes the previous tenant conversations', async () => {
  baseApiState()
  api.listConversations.mockImplementation((employeeId: string, _query: unknown, fakeUser: string) => Promise.resolve({
    items: fakeUser === 'admin-local' ? [{
      conversation_id: 'tenant-a-conversation', title: '租户 A 工作',
      employee: { employee_id: employeeId, employee_name: '海豚调度数仓开发' },
      session_id: 'session-a', last_message: null, last_run: null,
      pending_approval_count: 0, updated_at: '2026-11-19T08:30:00Z',
    }] : [{
      conversation_id: 'tenant-b-conversation', title: '租户 B 工作',
      employee: { employee_id: employeeId, employee_name: '海豚调度数仓开发' },
      session_id: 'session-b', last_message: null, last_run: null,
      pending_approval_count: 0, updated_at: '2026-11-19T08:31:00Z',
    }],
    next_cursor: null,
  }))
  const view = renderPage()
  expect(await screen.findByText('租户 A 工作')).toBeInTheDocument()

  identity.fakeUser = 'admin-other'
  view.rerender(
    <QueryClientProvider client={view.queryClient}>
      <MemoryRouter><ConversationWorkbenchPage /></MemoryRouter>
    </QueryClientProvider>,
  )

  expect(await screen.findByText('租户 B 工作')).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByText('租户 A 工作')).not.toBeInTheDocument())
  expect(api.listConversations).toHaveBeenCalledWith('employee-1', expect.any(Object), 'admin-other')
})

test('single-agent workspace continues into the standalone team collaboration route', async () => {
  baseApiState()
  api.listTeams.mockResolvedValue({ items: [{ team_id: 'team-1', version: 2, status: 'PUBLISHED' }] })
  api.continueConversationAsTeam.mockResolvedValue({ conversation_id: 'team-conversation-1' })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/enterprise/employee-chat']}>
        <Routes>
          <Route path="/enterprise/employee-chat" element={<ConversationWorkbenchPage />} />
          <Route path="/enterprise/team-collaboration" element={<h1>独立团队协作页面</h1>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )

  expect(await screen.findByText('ODS 到 DWD 工作流')).toBeInTheDocument()
  expect(screen.queryByRole('tablist', { name: '工作台模式' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: '以团队协作继续' }))

  expect(api.continueConversationAsTeam).toHaveBeenCalledWith(
    'conversation-1',
    { team_id: 'team-1', team_version: 2 },
    'admin-local',
  )
  expect(await screen.findByRole('heading', { name: '独立团队协作页面' })).toBeInTheDocument()
})
