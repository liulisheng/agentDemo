import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import {
  approveToolApproval,
  bindConversationAgent,
  cancelRun,
  createConversation,
  continueConversationAsTeam,
  createSession,
  getDigitalEmployee,
  getRun,
  getRunReasoning,
  getReasoningPolicy,
  getRunTrace,
  getToolApproval,
  listConversationMessages,
  listQueuedRuns,
  listTeams,
  listConversations,
  listDeployments,
  rejectToolApproval,
  submitConversationTurn,
  deleteRunReasoning,
  updateReasoningPolicy,
  getConversationWorkspace,
  listConversationWorkspaceFiles,
  listConversationArtifacts,
  previewArtifact,
  downloadArtifact,
} from '../../api/client'
import type {
  ConversationApiSummary,
  ConversationMessage,
  QueuedRunSummary,
  RunDetails,
  RunTrace,
  ReasoningPayload,
  ToolApprovalPreview,
} from '../../api/client'
import { useTenantContext } from '../management/TenantContext'
import { DeploymentRuntimeConfigurationDialog } from './DeploymentRuntimeConfigurationDialog'
import { ReasoningPolicyDialog } from './ReasoningPolicyDialog'
import {
  ConversationWorkbench,
  type WorkbenchConversation,
  type WorkbenchRunStatus,
  type WorkbenchSnapshot,
  type WorkbenchTimelineEvent,
  type WorkbenchReasoningPolicy,
  type WorkbenchQueueNotice,
  type WorkbenchQueuedRun,
} from './ConversationWorkbench'

interface EmployeeOption {
  id: string
  name: string
  deploymentId: string
  deploymentStatus: 'ACTIVE' | 'DISABLED' | 'PENDING_CONFIGURATION'
  runtimeConfigVersion: number | null
}

interface WorkbenchConversationContext extends WorkbenchConversation {
  employeeId: string
  employeeName: string
  sessionId: string
  runId: string | null
}

interface PendingTurn {
  conversationId: string
  employeeId: string
  text: string
  idempotencyKey: string
  requestKey: string
}

interface CachedRunResult {
  conversationId: string
  text: string
}

type ApprovalAction =
  | { kind: 'approve'; approvalId: string; previewSha256: string }
  | { kind: 'reject'; approvalId: string }

const terminalRunStates = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED', 'UNKNOWN'])
const terminalApprovalStates = new Set(['REJECTED', 'EXPIRED', 'SUCCEEDED', 'FAILED', 'UNKNOWN'])

function normalizedStatus(value: string | undefined): WorkbenchRunStatus | undefined {
  const status = value?.toUpperCase() as WorkbenchRunStatus | undefined
  return status
}

function errorMessage(error: unknown): string | null {
  return error instanceof Error ? error.message : null
}

function randomIdempotencyKey(): string {
  const bytes = new Uint8Array(16)
  window.crypto.getRandomValues(bytes)
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

async function loadEmployeeOptions(fakeUser: string): Promise<EmployeeOption[]> {
  const deployments = []
  let cursor: string | null = null
  do {
    const page = await listDeployments({ limit: 200, cursor }, fakeUser)
    deployments.push(...page.items.filter((item) => item.status === 'ACTIVE' || item.status === 'PENDING_CONFIGURATION'))
    cursor = page.next_cursor ?? null
  } while (cursor)

  const selectedDeployments = new Map<string, (typeof deployments)[number]>()
  for (const deployment of deployments) {
    const current = selectedDeployments.get(deployment.employee_id)
    if (
      !current
      || deployment.version > current.version
      || (deployment.version === current.version && deployment.status === 'ACTIVE')
    ) {
      selectedDeployments.set(deployment.employee_id, deployment)
    }
  }

  return Promise.all([...selectedDeployments.values()].map(async (deployment) => {
    const employee = await getDigitalEmployee(deployment.employee_id, fakeUser)
    return {
      id: deployment.employee_id,
      name: employee.name,
      deploymentId: deployment.id,
      deploymentStatus: deployment.status,
      runtimeConfigVersion: deployment.runtime_config_version,
    }
  }))
}

function mapConversation(value: ConversationApiSummary): WorkbenchConversationContext {
  return {
    id: value.conversation_id,
    title: value.title,
    preview: value.last_message?.preview ?? '',
    updatedAt: value.updated_at,
    runStatus: normalizedStatus(value.last_run?.status),
    pendingApprovalCount: value.pending_approval_count,
    employeeId: value.employee.employee_id,
    employeeName: value.employee.employee_name,
    sessionId: value.session_id,
    runId: value.last_run?.run_id ?? null,
  }
}

function mapQueuedRun(value: QueuedRunSummary): WorkbenchQueuedRun {
  return {
    runId: value.run_id,
    sessionId: value.session_id,
    employeeId: value.employee_id,
    employeeName: value.employee_name,
    conversationId: value.conversation_id,
    conversationTitle: value.conversation_title,
    createdAt: value.created_at,
  }
}

function mapMessage(value: ConversationMessage): WorkbenchTimelineEvent {
  const isUser = value.source.toLowerCase() === 'user'
  return {
    id: value.id,
    role: isUser ? 'user' : 'assistant',
    text: value.text,
    createdAt: value.created_at ?? undefined,
  }
}

function attributeText(attributes: Record<string, unknown>, ...keys: string[]): string | undefined {
  for (const key of keys) {
    const value = attributes[key]
    if (typeof value === 'string' && value.trim()) return value
  }
  return undefined
}

function mapTrace(trace: RunTrace | undefined, currentRunStatus?: WorkbenchRunStatus): WorkbenchTimelineEvent[] {
  if (!trace) return []
  const toolNameByCallId = new Map<string, string>()
  const toolResultByCallId = new Map<string, RunTrace['spans'][number]>()
  for (const span of trace.spans) {
    const eventType = attributeText(span.attributes, 'event_type')
    const callId = attributeText(span.attributes, 'tool_call_id', 'call_id')
    if (!callId) continue
    if (eventType === 'tool/call') {
      const toolName = attributeText(span.attributes, 'tool_name', 'remote_tool_name', 'name')
      if (toolName) toolNameByCallId.set(callId, toolName)
    } else if (eventType === 'tool/result') {
      toolResultByCallId.set(callId, span)
    }
  }

  return trace.spans.map((span) => {
    const eventType = attributeText(span.attributes, 'event_type')
    const toolCallId = attributeText(span.attributes, 'tool_call_id', 'call_id')
    const toolName = attributeText(span.attributes, 'tool_name', 'remote_tool_name', 'name')
      ?? (toolCallId ? toolNameByCallId.get(toolCallId) : undefined)
    const status = traceStatusLabel(span.status)
    // 根 Run span 只在启动时写入 running；展示时以 Run 查询的最新状态为准，避免结束后仍显示进行中。
    const displayStatus = span.span_type === 'run'
      ? runStatusLabel(currentRunStatus) ?? status
      : status
    const createdAt = attributeText(span.attributes, 'created_at')
    const actionableRunStatus = span.span_type === 'run' && currentRunStatus
      ? currentRunStatus.toLowerCase()
      : span.status.toLowerCase()
    const actionableState = ['awaiting_approval', 'failed', 'rejected', 'cancelled', 'unknown'].includes(actionableRunStatus)
    const phaseExplanation: Record<string, { label: string; text: string; status: string }> = {
      reasoning_started: { label: '模型处理', text: '员工正在分析任务。', status: '进行中' },
      'reasoning/start': { label: '模型处理', text: '员工正在分析任务。', status: '进行中' },
      reasoning_completed: { label: '模型处理', text: '模型分析阶段已完成。', status: '已完成' },
      'reasoning/end': { label: '模型处理', text: '模型分析阶段已完成。', status: '已完成' },
    }
    const phase = eventType ? phaseExplanation[eventType] : undefined
    if (phase) {
      return {
        id: `span-${span.id}`,
        role: 'run',
        label: phase.label,
        status: phase.status,
        text: phase.text,
        detail: eventType,
        internal: true,
        createdAt,
      }
    }
    const visibleSpanPhase: Record<string, { label: string; text: string }> = {
      approval: { label: '等待审批', text: '当前步骤需要授权确认后继续。' },
      context: { label: '上下文已准备', text: '员工指令、Skill 和工具权限已为本次 Run 固定。' },
      model: { label: '模型处理', text: '模型正在分析任务或生成答复。' },
      result: { label: '结果已保存', text: '本轮 Run 的最终结果已记录。' },
    }
    const visiblePhase = visibleSpanPhase[span.span_type]
    if (visiblePhase) {
      return {
        id: `span-${span.id}`,
        role: 'run',
        label: visiblePhase.label,
        status,
        text: visiblePhase.text,
        detail: eventType,
        internal: span.span_type !== 'approval' && !actionableState,
        createdAt,
      }
    }
    if (span.span_type === 'tool') {
      const toolLabel = readableToolName(toolName)
      if (eventType === 'tool/result') {
        const failed = span.attributes.is_error === true
        const matchingCall = trace.spans.find((candidate) =>
          attributeText(candidate.attributes, 'event_type') === 'tool/call'
          && attributeText(candidate.attributes, 'call_id', 'tool_call_id') === toolCallId,
        )
        return {
          id: `span-${span.id}`,
          role: 'tool',
          label: `工具结果 · ${toolLabel}`,
          toolName,
          status: failed ? '失败' : '成功',
          text: failed
            ? matchingCall ? '工具返回错误；原始结果正文已隐藏。' : `${toolLabel}执行失败；请查看安全错误摘要。`
            : matchingCall ? '工具结果已记录；原始结果正文未写入 Trace。' : `${toolLabel}已完成。`,
          detail: toolName,
          internal: Boolean(matchingCall),
          createdAt,
        }
      }
      if (eventType === 'tool/call') {
        const awaitingApproval = span.status === 'awaiting_approval'
        const callId = attributeText(span.attributes, 'call_id', 'tool_call_id')
        const result = callId ? toolResultByCallId.get(callId) : undefined
        const failed = result?.attributes.is_error === true
        return {
          id: `span-${span.id}`,
          role: 'tool',
          label: awaitingApproval ? '审批预览' : '工具操作',
          toolName,
          status: awaitingApproval ? '等待你确认' : failed ? '失败' : result ? '成功' : status,
          text: awaitingApproval
            ? `${toolLabel}的预览已生成，等待 Run 发起人确认。`
            : failed
              ? `${toolLabel}执行失败；请展开执行详情查看脱敏摘要。`
              : result
                ? `${toolLabel} · 已完成`
                : span.status === 'running'
                  ? `${toolLabel}正在执行。`
                  : `执行${toolLabel}。`,
          detail: toolName,
          createdAt,
        }
      }
      return {
        id: `span-${span.id}`,
        role: 'tool',
        label: '工具事件',
        toolName,
        status,
        text: eventType === 'tool_denied' ? '工具调用被运行策略拒绝。' : `${toolLabel}。`,
        detail: eventType,
        createdAt,
      }
    }

    const eventExplanation: Record<string, { label: string; text: string }> = {
      'agent/inbox/spliced': { label: '整理本轮对话信息', text: '已从当前会话中整理出本轮要处理的消息。' },
      'turn/start': { label: '开始处理任务', text: '员工开始处理这一轮任务。' },
      'step/start': { label: '模型步骤开始', text: '开始一个模型处理步骤。' },
      'system/message': { label: '加载员工指令', text: '本次 Run 使用的员工指令已载入。' },
      'user/message': { label: '接收任务', text: '已将你的请求交给员工处理。' },
      'request/header': { label: '准备模型请求', text: '正在准备模型调用所需的请求信息。' },
      'request/context': { label: '整理模型输入', text: '正在整理本次模型调用需要的上下文。' },
      'session/title': { label: '更新会话标题', text: '已更新 Harness 会话标题。' },
      'assistant/message': { label: '模型阶段答复', text: '模型返回一个阶段性结果。' },
      'step/end': { label: '模型步骤完成', text: '一个模型处理步骤已经完成。' },
      'turn/end': { label: '模型处理完成', text: '本轮模型处理已经结束。' },
      workspace_collection_completed: { label: '文件收集完成', text: '工作区文件已检查并登记交付状态。' },
    }
    const spanExplanation: Record<string, { label: string; text: string }> = {
      session: { label: '会话已准备', text: '员工会话已创建或恢复。' },
      run: { label: '任务运行状态', text: `本轮任务状态：${status}。` },
      skill: { label: 'Skill 已加载', text: '本次 Run 固定版本的 Skill 已选定。' },
      context: { label: '上下文已准备', text: '员工指令、Skill 和工具权限已为本次 Run 固定。' },
      model: { label: '模型处理', text: '模型正在分析任务或生成答复。' },
      result: { label: '结果已保存', text: '本轮 Run 的最终结果已记录。' },
      runtime: { label: '其他执行步骤', text: '运行时完成一个内部步骤。' },
    }
    const workspaceExplanation: Record<string, { label: string; text: string }> = {
      ready: { label: '工作区已准备', text: '已为本次对话分配隔离的文件工作区。' },
      mounted: { label: '工作区已挂载', text: '当前 Run 已获得本会话工作区租约。' },
      collected: { label: '文件已收集', text: 'Run 完成后已检查文件变更并登记交付状态。' },
      released: { label: '工作区租约已释放', text: '当前 Run 已释放文件操作租约。' },
      failed: { label: '工作区准备失败', text: '文件工作区未能准备完成。' },
    }
    const explanation = span.span_type === 'workspace'
      ? workspaceExplanation[span.status.toLowerCase()] ?? { label: '工作区状态', text: `工作区状态：${status}。` }
      : spanExplanation[span.span_type] ?? { label: '其他执行步骤', text: '运行时完成一个内部步骤。' }
    const eventExplanationForSpan = eventType ? eventExplanation[eventType] : undefined
    const isUnknownRuntimeEvent = span.span_type === 'runtime' && !eventExplanationForSpan
    const actionableRunLabel: Record<string, string> = {
      failed: '运行失败',
      rejected: '运行已拒绝',
      cancelled: '运行已取消',
      unknown: '结果待对账',
      awaiting_approval: '等待审批',
    }
    return {
      id: `span-${span.id}`,
      role: 'run',
      label: actionableState
        ? (actionableRunLabel[actionableRunStatus] ?? explanation.label)
        : eventExplanationForSpan?.label ?? explanation.label,
      status: displayStatus,
      text: actionableState
        ? (eventExplanationForSpan?.text ?? `运行状态：${displayStatus}。请查看可用的错误摘要或下一步操作。`)
        : (eventExplanationForSpan?.text ?? (span.span_type === 'run' ? `本轮任务状态：${displayStatus}。` : explanation.text)),
      detail: isUnknownRuntimeEvent ? eventType : undefined,
      internal: !actionableState,
      createdAt,
    }
  })
}

function traceStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    started: '已启动',
    ready: '已准备',
    mounted: '已挂载',
    collected: '已收集',
    released: '已释放',
    running: '进行中',
    selected: '已选择',
    assembled: '已准备',
    succeeded: '已完成',
    failed: '失败',
    awaiting_approval: '等待审批',
    rejected: '已拒绝',
    unknown: '结果待对账',
  }
  return labels[status.toLowerCase()] ?? status
}

function runStatusLabel(status: WorkbenchRunStatus | undefined): string | undefined {
  if (!status) return undefined
  const labels: Partial<Record<WorkbenchRunStatus, string>> = {
    QUEUED: '排队中',
    STARTING: '准备运行',
    RUNNING: '进行中',
    CANCELLING: '正在取消',
    AWAITING_APPROVAL: '等待审批',
    SUCCEEDED: '已完成',
    FAILED: '失败',
    CANCELLED: '已取消',
    UNKNOWN: '结果待对账',
  }
  return labels[status]
}

function mapRunFailure(
  status: WorkbenchRunStatus | undefined,
  runId: string | null,
  errorCategory: string | null | undefined,
): WorkbenchTimelineEvent | null {
  if (status !== 'FAILED' || !runId) return null
  const explanations: Record<string, { reason: string; nextStep: string }> = {
    SANDBOX_PROVIDER_UNAVAILABLE: {
      reason: '沙箱执行环境当前不可用。任务尚未执行，也没有回退到 Worker 宿主机。',
      nextStep: '联系管理员完成沙箱后端部署和验收，再重新提交。',
    },
    SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED: {
      reason: '当前沙箱不支持此任务需要的执行能力。任务没有在 Worker 宿主机执行。',
      nextStep: '联系管理员检查沙箱后端能力和员工运行策略。',
    },
    ENGINE_CONFIGURATION_REQUIRED: {
      reason: '员工的模型运行配置暂不可用，任务未能完成。',
      nextStep: '联系管理员检查 Engine、ModelRoute 和凭据配置。',
    },
    SANDBOX_RUNTIME_EXECUTION_FAILED: {
      reason: '沙箱内执行失败，未生成可用结果。',
      nextStep: '展开运行日志查看脱敏步骤；确认操作安全后再重新提交。',
    },
  }
  const explanation = errorCategory
    ? explanations[errorCategory]
    : undefined
  const safeExplanation = explanation ?? {
    reason: '本轮任务执行失败，当前没有可展示的详细原因。',
    nextStep: '展开运行日志，或联系管理员排查。',
  }
  return {
    id: `run-failure-${runId}`,
    role: 'run',
    label: '运行失败',
    status: '失败',
    text: `失败原因：${safeExplanation.reason}\n下一步：${safeExplanation.nextStep}`,
    internal: false,
    alert: true,
  }
}

function readableToolName(toolName: string | undefined): string {
  const names: Record<string, string> = {
    dolphinscheduler_projects_list: '读取 DolphinScheduler 项目列表',
    dolphinscheduler_datasources_list: '读取 DolphinScheduler 数据源列表',
    dolphinscheduler_workflows_list: '读取 DolphinScheduler 工作流列表',
    dolphinscheduler_workflow_create_multi_preview: '预览创建多节点工作流',
    dolphinscheduler_workflow_create_preview: '预览创建工作流',
    dolphinscheduler_project_create_preview: '预览创建项目',
    dolphinscheduler_datasource_create_preview: '预览创建数据源',
  }
  return (toolName && names[toolName]) || 'DolphinScheduler 工具'
}

function snapshotFromRun(
  run: RunDetails | undefined,
  conversation: WorkbenchConversationContext | null,
): WorkbenchSnapshot | null {
  if (!run || !conversation) return null
  return {
    employeeName: conversation.employeeName,
    employeeVersion: run.snapshot.employee_version,
    sessionId: conversation.sessionId,
    skills: run.snapshot.skill_ids,
    allowedTools: run.snapshot.tool_ids,
    engineName: run.snapshot.engine_name,
    executionProfileVersion: run.snapshot.execution_profile_version,
    modelRouteAlias: run.snapshot.model_route_snapshot?.route_alias,
    modelName: run.snapshot.model_route_snapshot?.model_id ?? run.snapshot.model_alias ?? undefined,
    runtimeConfigVersion: run.snapshot.runtime_config_version,
    workspaceProfileId: run.snapshot.workspace_profile_id ?? undefined,
    workspaceProfileVersion: run.snapshot.workspace_profile_version ?? undefined,
    workspaceFileOperations: run.snapshot.workspace_file_operations ?? [],
    runtimeProfileSource: run.snapshot.runtime_profile_source,
    runtimeModelRouteSource: run.snapshot.runtime_model_route_source,
    runtimeOptions: run.snapshot.runtime_options,
  }
}

function getApprovalId(trace: RunTrace | undefined): string | null {
  for (const span of trace?.spans ?? []) {
    const approvalId = span.attributes.approval_ref
    if (typeof approvalId === 'string' && approvalId) return approvalId
  }
  return null
}

/** 员工工作台数据容器：按当前租户读取对话，并通过平台 API 提交和审批。 */
export function ConversationWorkbenchPage() {
  const { fakeUser, currentIdentity } = useTenantContext()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [selectedEmployeeId, setSelectedEmployeeId] = useState<string | null>(null)
  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null)
  const [runIdOverrides, setRunIdOverrides] = useState<Record<string, string>>({})
  const [reasoningRequestedRunId, setReasoningRequestedRunId] = useState<string | null>(null)
  const [cachedRunResults, setCachedRunResults] = useState<Record<string, CachedRunResult>>({})
  const [optimisticConversation, setOptimisticConversation] = useState<WorkbenchConversationContext | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [runtimeConfigOpen, setRuntimeConfigOpen] = useState(false)
  const [reasoningPolicyOpen, setReasoningPolicyOpen] = useState(false)
  const [runtimeConfigNotice, setRuntimeConfigNotice] = useState<string | null>(null)
  const [queuedRunsOpen, setQueuedRunsOpen] = useState(false)
  const [queuedRunsNotice, setQueuedRunsNotice] = useState<WorkbenchQueueNotice | null>(null)
  const previousFakeUser = useRef(fakeUser)
  const turnKeys = useRef(new Map<string, string>())
  const approvalKeys = useRef(new Map<string, string>())

  const employeesQuery = useQuery({
    queryKey: ['workbench-employees', fakeUser],
    queryFn: () => loadEmployeeOptions(fakeUser),
  })
  const reasoningPolicyQuery = useQuery({
    queryKey: ['workbench-reasoning-policy', fakeUser],
    queryFn: () => getReasoningPolicy(fakeUser),
  })
  const employeeOptions = employeesQuery.data ?? []
  const activeEmployeeId = selectedEmployeeId ?? employeeOptions[0]?.id ?? null
  const activeEmployee = employeeOptions.find((employee) => employee.id === activeEmployeeId) ?? null

  const conversationsQuery = useInfiniteQuery({
    queryKey: ['workbench-conversations', fakeUser, activeEmployeeId],
    queryFn: ({ pageParam }) => listConversations(
      activeEmployeeId ?? '',
      { limit: 20, cursor: pageParam as string | null },
      fakeUser,
    ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: Boolean(activeEmployeeId),
  })
  const queuedRunsQuery = useInfiniteQuery({
    queryKey: ['workbench-queued-runs', fakeUser],
    queryFn: ({ pageParam }) => listQueuedRuns(
      { limit: 20, cursor: pageParam as string | null },
      fakeUser,
    ),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: queuedRunsOpen ? 10_000 : false,
    retry: 1,
  })
  const queuedRuns = useMemo(
    () => queuedRunsQuery.data?.pages.flatMap((page) => page.items.map(mapQueuedRun)) ?? [],
    [queuedRunsQuery.data],
  )
  const queuedRunsTotal = queuedRunsQuery.data?.pages[0]?.total ?? 0
  const cancelQueuedRunMutation = useMutation({
    mutationFn: (runIdToCancel: string) => cancelRun(runIdToCancel, fakeUser),
    onMutate: () => {
      setQueuedRunsNotice({ kind: 'info', text: '正在提交取消请求…' })
    },
    onSuccess: async (run) => {
      const status = run.status.toUpperCase()
      if (status === 'CANCELLED') {
        setQueuedRunsNotice({ kind: 'success', text: '已取消排队；Worker 不会再领取这项 Run。' })
      } else if (status === 'CANCELLING') {
        setQueuedRunsNotice({ kind: 'info', text: 'Run 已被 Worker 领取，正在取消；请稍后查看最新状态。' })
      } else {
        setQueuedRunsNotice({ kind: 'info', text: `Run 状态已变为“${runStatusLabel(run.status as WorkbenchRunStatus) ?? run.status}”，队列已刷新。` })
      }
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workbench-queued-runs', fakeUser] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-run', fakeUser, run.id] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-conversations', fakeUser] }),
      ])
    },
    onError: () => {
      setQueuedRunsNotice({ kind: 'error', text: '取消请求失败，排队状态未确认；重试前请刷新队列。' })
      void queuedRunsQuery.refetch()
    },
  })

  const serverConversations = useMemo(
    () => conversationsQuery.data?.pages.flatMap((page) => page.items.map(mapConversation)) ?? [],
    [conversationsQuery.data],
  )
  const conversationContexts = useMemo(() => {
    const rows = [...serverConversations]
    if (
      optimisticConversation
      && optimisticConversation.employeeId === activeEmployeeId
      && !rows.some((row) => row.id === optimisticConversation.id)
    ) {
      rows.unshift(optimisticConversation)
    }
    return rows
  }, [activeEmployeeId, optimisticConversation, serverConversations])

  const selectedConversation = conversationContexts.find((item) => item.id === selectedConversationId) ?? null
  const runId = selectedConversation
    ? runIdOverrides[selectedConversation.id] ?? selectedConversation.runId
    : null

  useEffect(() => {
    setReasoningRequestedRunId(null)
  }, [runId])

  const messagesQuery = useQuery({
    queryKey: ['workbench-messages', fakeUser, selectedConversation?.id],
    queryFn: () => listConversationMessages(selectedConversation?.id ?? '', fakeUser),
    enabled: Boolean(selectedConversation),
  })
  const runQuery = useQuery({
    queryKey: ['workbench-run', fakeUser, runId],
    queryFn: () => getRun(runId ?? '', fakeUser),
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.status.toUpperCase()
      return status && terminalRunStates.has(status) ? false : 2000
    },
  })
  const traceQuery = useQuery({
    queryKey: ['workbench-run-trace', fakeUser, runId],
    queryFn: () => getRunTrace(runId ?? '', fakeUser),
    enabled: Boolean(runId),
    refetchInterval: (query) => {
      const status = query.state.data?.run.status.toUpperCase()
      return status && terminalRunStates.has(status) ? false : 3000
    },
  })
  const reasoningQuery = useQuery<ReasoningPayload>({
    queryKey: ['workbench-reasoning', fakeUser, runId],
    queryFn: () => getRunReasoning(runId ?? '', fakeUser),
    enabled: Boolean(runId) && reasoningRequestedRunId === runId,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status && ['AVAILABLE', 'TRUNCATED', 'EXPIRED', 'DELETED', 'UNAVAILABLE', 'DISABLED'].includes(status)
        ? false
        : 3000
    },
  })
  const approvalId = getApprovalId(traceQuery.data)
  const approvalQuery = useQuery({
    queryKey: ['workbench-approval', fakeUser, approvalId],
    queryFn: () => getToolApproval(approvalId ?? '', fakeUser),
    enabled: Boolean(approvalId) && runQuery.data?.status.toUpperCase() === 'AWAITING_APPROVAL',
    refetchInterval: (query) => {
      const state = query.state.data?.state.toUpperCase()
      return state && terminalApprovalStates.has(state) ? false : 3000
    },
  })
  const workspaceQuery = useQuery({
    queryKey: ['conversation-workspace', fakeUser, selectedConversation?.id],
    queryFn: () => getConversationWorkspace(selectedConversation!.id, fakeUser),
    enabled: Boolean(selectedConversation),
    retry: 1,
  })
  const workspaceFilesQuery = useQuery({
    queryKey: ['conversation-workspace-files', fakeUser, selectedConversation?.id],
    queryFn: () => listConversationWorkspaceFiles(selectedConversation!.id, true, fakeUser),
    enabled: Boolean(selectedConversation),
    retry: 1,
  })
  const artifactsQuery = useInfiniteQuery({
    queryKey: ['conversation-artifacts', fakeUser, selectedConversation?.id],
    queryFn: ({ pageParam }) => listConversationArtifacts(selectedConversation!.id, { cursor: pageParam as string | null, limit: 50 }, fakeUser),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    enabled: Boolean(selectedConversation),
    refetchInterval: (query) => query.state.data?.pages.some((page) => page.items.some((artifact) => artifact.status === 'SCANNING')) ? 2500 : false,
    retry: 1,
  })
  useEffect(() => {
    const status = runQuery.data?.status.toUpperCase()
    if (!selectedConversation || !runId || !status || !terminalRunStates.has(status)) return
    // Worker 收集 Artifact 后才将 Run 标记为 terminal；此时刷新清单，确保新文件不用手动重载页面即可出现。
    void Promise.all([
      queryClient.invalidateQueries({ queryKey: ['conversation-workspace', fakeUser, selectedConversation.id] }),
      queryClient.invalidateQueries({ queryKey: ['conversation-workspace-files', fakeUser, selectedConversation.id] }),
      queryClient.invalidateQueries({ queryKey: ['conversation-artifacts', fakeUser, selectedConversation.id] }),
    ])
  }, [fakeUser, queryClient, runId, runQuery.data?.status, selectedConversation?.id])
  const [previewArtifactId, setPreviewArtifactId] = useState<string | null>(null)
  const artifactPreviewQuery = useQuery({
    queryKey: ['conversation-artifact-preview', fakeUser, previewArtifactId],
    queryFn: () => previewArtifact(previewArtifactId!, fakeUser),
    enabled: Boolean(previewArtifactId),
    retry: 1,
  })

  useEffect(() => {
    if (previousFakeUser.current === fakeUser) return
    previousFakeUser.current = fakeUser
    setSelectedEmployeeId(null)
    setSelectedConversationId(null)
    setRunIdOverrides({})
    setCachedRunResults({})
    setOptimisticConversation(null)
    setActionError(null)
    setRuntimeConfigNotice(null)
    setQueuedRunsOpen(false)
    setQueuedRunsNotice(null)
    cancelQueuedRunMutation.reset()
  }, [fakeUser])

  useEffect(() => {
    if (optimisticConversation && serverConversations.some((row) => row.id === optimisticConversation.id)) {
      setOptimisticConversation(null)
    }
  }, [optimisticConversation, serverConversations])

  useEffect(() => {
    const result = runQuery.data
    if (!selectedConversation || !runId || result?.id !== runId || !result.result) return
    setCachedRunResults((current) => {
      const previous = current[result.id]
      if (previous?.conversationId === selectedConversation.id && previous.text === result.result) {
        return current
      }
      return {
        ...current,
        [result.id]: { conversationId: selectedConversation.id, text: result.result },
      }
    })
  }, [runId, runQuery.data, selectedConversation?.id])

  useEffect(() => {
    if (!selectedConversationId || !conversationContexts.some((row) => row.id === selectedConversationId)) {
      setSelectedConversationId(conversationContexts[0]?.id ?? null)
    }
  }, [conversationContexts, selectedConversationId])

  const createConversationMutation = useMutation({
    mutationFn: async () => {
      if (!activeEmployee || activeEmployee.deploymentStatus !== 'ACTIVE') throw new Error('请先为当前员工保存运行配置')
      const session = await createSession(activeEmployee.deploymentId, fakeUser)
      const conversation = await createConversation({
        title: `新对话 ${new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date())}`,
        is_group: false,
      }, fakeUser)
      await bindConversationAgent(conversation.id, {
        employee_id: activeEmployee.id,
        employee_name: activeEmployee.name,
        session_id: session.id,
      }, fakeUser)
      return {
        id: conversation.id,
        title: conversation.title,
        preview: '',
        updatedAt: new Date().toISOString(),
        pendingApprovalCount: 0,
        employeeId: activeEmployee.id,
        employeeName: activeEmployee.name,
        sessionId: session.id,
        runId: null,
      } satisfies WorkbenchConversationContext
    },
    onSuccess: async (conversation) => {
      setActionError(null)
      setRuntimeConfigNotice(null)
      setOptimisticConversation(conversation)
      setSelectedConversationId(conversation.id)
      await queryClient.invalidateQueries({ queryKey: ['workbench-conversations', fakeUser, activeEmployeeId] })
    },
    onError: (error) => setActionError(errorMessage(error) ?? '新建对话失败'),
  })

  const submitTurnMutation = useMutation({
    mutationFn: (turn: PendingTurn) => submitConversationTurn(
      turn.conversationId,
      { text: turn.text, employee_id: turn.employeeId, idempotency_key: turn.idempotencyKey },
      fakeUser,
    ),
    onSuccess: async (submission, turn) => {
      turnKeys.current.delete(turn.requestKey)
      setActionError(null)
      setRunIdOverrides((current) => ({ ...current, [turn.conversationId]: submission.run_id }))
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workbench-conversations', fakeUser, activeEmployeeId] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-messages', fakeUser, turn.conversationId] }),
      ])
    },
    onError: (error) => setActionError(errorMessage(error) ?? '任务提交失败；草稿仍保留在输入框中'),
  })

  const approvalMutation = useMutation({
    mutationFn: (action: ApprovalAction) => {
      if (action.kind === 'approve') {
        const key = approvalKeys.current.get(action.approvalId) ?? randomIdempotencyKey()
        approvalKeys.current.set(action.approvalId, key)
        return approveToolApproval(action.approvalId, {
          preview_sha256: action.previewSha256,
          idempotency_key: key,
        }, fakeUser)
      }
      return rejectToolApproval(action.approvalId, fakeUser)
    },
    onSuccess: async (_result, action) => {
      setActionError(null)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workbench-approval', fakeUser, action.approvalId] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-run', fakeUser, runId] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-run-trace', fakeUser, runId] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-conversations', fakeUser, activeEmployeeId] }),
      ])
    },
    onError: (error) => setActionError(errorMessage(error) ?? '审批提交失败'),
  })

  const deleteReasoningMutation = useMutation({
    mutationFn: () => deleteRunReasoning(runId ?? '', fakeUser),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['workbench-reasoning', fakeUser, runId] })
    },
    onError: (error) => setActionError(errorMessage(error) ?? '删除思考链失败'),
  })

  const reasoningPolicyMutation = useMutation({
    mutationFn: (input: Pick<WorkbenchReasoningPolicy, 'enabled' | 'retention_days' | 'max_bytes' | 'redaction_version'>) => updateReasoningPolicy(input, fakeUser),
    onSuccess: async () => {
      setReasoningPolicyOpen(false)
      await queryClient.invalidateQueries({ queryKey: ['workbench-reasoning-policy', fakeUser] })
    },
    onError: (error) => setActionError(errorMessage(error) ?? '保存思考链策略失败'),
  })

  const runStatus = normalizedStatus(runQuery.data?.status ?? selectedConversation?.runStatus)
  const workbenchConversations: WorkbenchConversation[] = conversationContexts.map((item) => ({
    id: item.id,
    title: item.title,
    preview: item.preview,
    updatedAt: item.updatedAt,
    runStatus: item.id === selectedConversationId ? runStatus : item.runStatus,
    pendingApprovalCount: item.pendingApprovalCount,
  }))
  const messages: WorkbenchTimelineEvent[] = (messagesQuery.data?.items ?? []).map(mapMessage)
  const traceEvents = mapTrace(traceQuery.data, runStatus)
  const failureSummary = mapRunFailure(
    runStatus,
    runId,
    runQuery.data?.id === runId ? runQuery.data.error_category : undefined,
  )
  const persistedAssistantTexts = new Set(
    messages.filter((event) => event.role === 'assistant').map((event) => event.text),
  )
  const runResultEventsById = new Map<string, WorkbenchTimelineEvent>()
  for (const [cachedRunId, cachedResult] of Object.entries(cachedRunResults)) {
    if (
      cachedResult.conversationId === selectedConversation?.id
      && cachedResult.text
      && !persistedAssistantTexts.has(cachedResult.text)
    ) {
      runResultEventsById.set(cachedRunId, {
        id: `run-result-${cachedRunId}`,
        role: 'assistant',
        text: cachedResult.text,
      })
    }
  }
  if (
    runQuery.data?.result
    && runQuery.data.id === runId
    && selectedConversation
    && !persistedAssistantTexts.has(runQuery.data.result)
  ) {
    runResultEventsById.set(runQuery.data.id, {
      id: `run-result-${runQuery.data.id}`,
      role: 'assistant',
      text: runQuery.data.result,
    })
  }
  const runResultEvents = [...runResultEventsById.values()]
  const timeline = [
    ...messages,
    ...(failureSummary ? [failureSummary] : []),
    ...traceEvents,
    ...runResultEvents,
  ]
  const snapshot = snapshotFromRun(runQuery.data, selectedConversation)
  const approval = approvalQuery.data
  const authorizedApproval = approval?.requested_by === fakeUser ? approval : undefined
  const canApprove = Boolean(
    authorizedApproval
    && authorizedApproval.state.toUpperCase() === 'PENDING'
    && approvalId,
  )
  const spanForApproval = traceQuery.data?.spans.find((span) => span.attributes.approval_ref === approvalId)
  const approvalToolName = spanForApproval
    ? attributeText(spanForApproval.attributes, 'tool_name', 'remote_tool_name', 'name')
    : undefined

  async function submitTurn(text: string) {
    if (!selectedConversation || !activeEmployeeId) return
    const requestKey = `${selectedConversation.id}\u0000${text}`
    const idempotencyKey = turnKeys.current.get(requestKey) ?? randomIdempotencyKey()
    turnKeys.current.set(requestKey, idempotencyKey)
    return submitTurnMutation.mutateAsync({
      conversationId: selectedConversation.id,
      employeeId: activeEmployeeId,
      text,
      idempotencyKey,
      requestKey,
    })
  }

  async function continueAsTeam() {
    if (!selectedConversation) return
    const teams = await listTeams(fakeUser)
    const team = teams.items.find((item) => item.status === 'PUBLISHED')
    if (!team) {
      setActionError('当前租户还没有已发布团队，请先创建并发布团队。')
      return
    }
    await continueConversationAsTeam(
      selectedConversation.id,
      { team_id: team.team_id, team_version: team.version },
      fakeUser,
    )
    navigate('/enterprise/team-collaboration')
  }

  const queryError = [employeesQuery.error, conversationsQuery.error, messagesQuery.error, runQuery.error, traceQuery.error]
    .map(errorMessage)
    .find(Boolean)
  const error = actionError ?? queryError ?? (
    approvalQuery.isError || (approval && approval.requested_by !== fakeUser)
      ? '审批预览不可用或当前身份无权查看。'
      : null
  )

  return (
    <>
    <ConversationWorkbench
      employeeName={activeEmployee?.name ?? '没有可运行的员工'}
      employeeOptions={employeeOptions.map(({ id, name }) => ({ id, name }))}
      selectedEmployeeId={activeEmployeeId ?? undefined}
      deploymentStatus={activeEmployee?.deploymentStatus}
      runtimeConfigVersion={activeEmployee?.runtimeConfigVersion}
      runtimeConfigNotice={runtimeConfigNotice}
      conversations={workbenchConversations}
      selectedConversationId={selectedConversationId}
      timeline={timeline}
      reasoning={reasoningQuery.data ?? null}
      reasoningLoading={reasoningQuery.isLoading || reasoningQuery.isFetching}
      reasoningError={errorMessage(reasoningQuery.error)}
      onOpenReasoning={() => { if (runId) setReasoningRequestedRunId(runId) }}
      onCloseReasoning={() => setReasoningRequestedRunId(null)}
      onRetryReasoning={() => {
        if (runId) setReasoningRequestedRunId(runId)
        void reasoningQuery.refetch()
      }}
      canManageReasoning={reasoningPolicyQuery.data?.can_manage_reasoning ?? false}
      reasoningBusy={deleteReasoningMutation.isPending}
      onDeleteReasoning={runId ? () => deleteReasoningMutation.mutateAsync() : undefined}
      reasoningPolicy={reasoningPolicyQuery.data ?? null}
      onOpenReasoningPolicy={reasoningPolicyQuery.data?.can_manage_reasoning ? () => setReasoningPolicyOpen(true) : undefined}
      snapshot={snapshot}
      workspaceFiles={workspaceFilesQuery.data?.items ?? []}
      workspaceEnabled={workspaceQuery.data?.enabled ?? false}
      workspaceCanRestore={(workspaceQuery.data?.file_operations ?? []).some((operation) => ['create', 'edit'].includes(operation))}
      onRestoreWorkspaceFile={(path) => { void submitTurn(`请在当前会话工作区恢复文件：${path}`) }}
      workspaceLoading={workspaceQuery.isLoading || workspaceFilesQuery.isLoading}
      workspaceError={workspaceQuery.error || workspaceFilesQuery.error ? '会话工作区读取失败，请重试。' : null}
      artifacts={artifactsQuery.data?.pages.flatMap((page) => page.items) ?? []}
      artifactsLoading={artifactsQuery.isLoading}
      artifactsError={artifactsQuery.isError ? '交付产物读取失败，请重试。' : null}
      hasMoreArtifacts={Boolean(artifactsQuery.hasNextPage)}
      artifactsLoadingMore={artifactsQuery.isFetchingNextPage}
      onLoadMoreArtifacts={() => { void artifactsQuery.fetchNextPage() }}
      artifactPreview={artifactPreviewQuery.data ?? null}
      artifactPreviewLoading={artifactPreviewQuery.isLoading}
      artifactPreviewError={artifactPreviewQuery.error ? 'Artifact 预览失败，请重试。' : null}
      artifactPreviewOpen={Boolean(previewArtifactId)}
      currentRunId={runId}
      queuedRuns={queuedRuns}
      queuedRunsTotal={queuedRunsTotal}
      queuedRunsLoading={queuedRunsQuery.isLoading}
      queuedRunsError={queuedRunsQuery.isError ? '排队任务列表读取失败，请重试。' : null}
      queuedRunsOpen={queuedRunsOpen}
      queuedRunsHasMore={Boolean(queuedRunsQuery.hasNextPage)}
      queuedRunsLoadingMore={queuedRunsQuery.isFetchingNextPage}
      cancelingQueuedRunId={cancelQueuedRunMutation.isPending ? cancelQueuedRunMutation.variables : null}
      queuedRunsNotice={queuedRunsNotice}
      onOpenQueuedRuns={() => {
        setQueuedRunsNotice(null)
        setQueuedRunsOpen(true)
        void queuedRunsQuery.refetch()
      }}
      onCloseQueuedRuns={() => setQueuedRunsOpen(false)}
      onRetryQueuedRuns={() => { void queuedRunsQuery.refetch() }}
      onLoadMoreQueuedRuns={() => { void queuedRunsQuery.fetchNextPage() }}
      onCancelQueuedRun={(queuedRunId) => cancelQueuedRunMutation.mutate(queuedRunId)}
      onCloseArtifactPreview={() => setPreviewArtifactId(null)}
      onRetryArtifactPreview={() => { void artifactPreviewQuery.refetch() }}
      onRetryWorkspace={() => {
        void workspaceQuery.refetch()
        void workspaceFilesQuery.refetch()
        void artifactsQuery.refetch()
      }}
      onPreviewArtifact={(artifactId) => setPreviewArtifactId(artifactId)}
      onDownloadArtifact={(artifactId, filename) => {
        void downloadArtifact(artifactId, fakeUser).then((blob) => {
          const url = URL.createObjectURL(blob)
          const link = document.createElement('a')
          link.href = url
          link.download = filename
          link.click()
          URL.revokeObjectURL(url)
        }).catch(() => setActionError('产物下载失败，请稍后重试。'))
      }}
      approval={authorizedApproval && runStatus === 'AWAITING_APPROVAL' ? {
        toolName: approvalToolName ?? authorizedApproval.tool_id,
        preview: authorizedApproval.preview,
        previewSha256: authorizedApproval.preview_sha256,
        expiresAt: authorizedApproval.expires_at,
        state: authorizedApproval.state,
      } : null}
      loading={employeesQuery.isLoading || conversationsQuery.isLoading}
      error={error}
      hasMore={Boolean(conversationsQuery.hasNextPage)}
      submitting={submitTurnMutation.isPending}
      approvalBusy={approvalMutation.isPending}
      onEmployeeChange={(employeeId) => {
        setSelectedEmployeeId(employeeId)
        setSelectedConversationId(null)
        setOptimisticConversation(null)
        setRuntimeConfigNotice(null)
      }}
      onSelectConversation={(conversationId) => {
        setSelectedConversationId(conversationId)
        setRuntimeConfigNotice(null)
      }}
      onLoadMore={() => { void conversationsQuery.fetchNextPage() }}
      onNewConversation={activeEmployee?.deploymentStatus === 'ACTIVE' ? () => createConversationMutation.mutate() : undefined}
      onOpenRuntimeConfig={activeEmployee ? () => setRuntimeConfigOpen(true) : undefined}
      onSubmit={submitTurn}
      onContinueAsTeam={() => void continueAsTeam()}
      onApprove={canApprove && approvalId ? (previewSha256) => {
        if (authorizedApproval?.preview_sha256 !== previewSha256) {
          setActionError('预览摘要已变化，请重新读取后再确认。')
          return
        }
        approvalMutation.mutate({ kind: 'approve', approvalId, previewSha256 })
      } : undefined}
      onReject={canApprove && approvalId ? () => approvalMutation.mutate({ kind: 'reject', approvalId }) : undefined}
    />
    <ReasoningPolicyDialog
      open={reasoningPolicyOpen}
      policy={reasoningPolicyQuery.data ?? null}
      busy={reasoningPolicyMutation.isPending}
      onClose={() => setReasoningPolicyOpen(false)}
      onSave={(input) => reasoningPolicyMutation.mutateAsync(input)}
    />
    <DeploymentRuntimeConfigurationDialog
      open={runtimeConfigOpen}
      deploymentId={activeEmployee?.deploymentId}
      employeeName={activeEmployee?.name}
      canEdit={currentIdentity.roleName === '管理员'}
      onClose={() => setRuntimeConfigOpen(false)}
      onSaved={() => {
        setRuntimeConfigOpen(false)
        if (selectedConversation) {
          setRuntimeConfigNotice('运行配置已更新；当前对话仍使用旧 Session 快照。点击“新对话”后使用新配置。')
        }
        void queryClient.invalidateQueries({ queryKey: ['workbench-employees', fakeUser] })
      }}
      onSavedAndCreate={() => {
        setRuntimeConfigOpen(false)
        createConversationMutation.mutate()
      }}
    />
    </>
  )
}
