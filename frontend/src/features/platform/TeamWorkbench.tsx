import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'

import {
  bundleTeamArtifacts,
  assignTeamTask,
  approveTeamPlan,
  cancelTeamTask,
  cancelTeamOrchestration,
  createTeamConversation,
  deliverTeamArtifacts,
  downloadArtifact,
  deleteRunReasoning,
  getConversationMessages,
  getOrchestrationReasoning,
  getReasoningPolicy,
  getRunReasoning,
  getTeam,
  getTeamActivity,
  listDigitalEmployees,
  listOrchestrationArtifacts,
  listOrchestrationEvents,
  listOrchestrationTasks,
  listTeamConversations,
  listTeamWorkerPools,
  listTeams,
  pauseTeamOrchestration,
  previewArtifact,
  replanTeamOrchestration,
  retryTeamTask,
  resumeTeamOrchestration,
  submitTeamTurn,
  updateReasoningPolicy,
} from '../../api/client'
import type {
  ConversationMessageSummary,
  OrchestrationEventSummary,
  OrchestrationTaskSummary,
  TeamArtifactSummary,
  TeamVersionSummary,
} from '../../api/client'
import { ReasoningPolicyDialog } from './ReasoningPolicyDialog'

interface TeamWorkbenchProps {
  fakeUser: string
}

type DialogKind = 'plan' | 'task' | 'event' | 'reasoning' | 'preview' | 'delivery' | null

const terminalTaskStatuses = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED', 'SKIPPED'])

function statusLabel(status: string): string {
  const labels: Record<string, string> = {
    DRAFT: '草稿', PUBLISHED: '已发布', PLANNING: '规划中', AWAITING_PLAN_APPROVAL: '等待确认',
    READY: '待执行', PROPOSED: '待执行', ASSIGNED: '已分配', CLAIMED: '已认领', RUNNING: '进行中',
    WAITING_APPROVAL: '等待审批', SUCCEEDED: '已完成', FAILED: '失败', BLOCKED: '阻塞',
    CANCELLED: '已取消', SKIPPED: '已跳过', PAUSED: '已暂停', PARTIAL_FAILED: '部分失败',
    UNKNOWN: '状态未知', CREATED: '已创建', UPLOADING: '上传中', SCANNING: '扫描中',
    DELIVERING: '交付中', DELIVERED: '已交付', EXPIRED: '已过期',
    DISABLED: '未启用思考链', CAPTURING: '正在收集思考链', AVAILABLE: '可查看',
    TRUNCATED: '已截断', UNAVAILABLE: '当前不可用', DELETED: '已删除',
  }
  return labels[status] ?? status
}

function routerStatusSummary(status: string | null | undefined, taskCount: number): string {
  if (status === 'PLANNING') return 'Router 正在生成团队计划。'
  if (status === 'FAILED') {
    return taskCount === 0
      ? 'Router 执行失败，任务计划未生成。'
      : 'Router 计划已生成，但当前编排执行失败。'
  }
  if (status === 'AWAITING_PLAN_APPROVAL') return 'Router 已生成计划，等待确认。'
  if (status && ['READY', 'RUNNING', 'PAUSED', 'SUCCEEDED', 'PARTIAL_FAILED'].includes(status)) {
    return 'Router 已生成团队计划。'
  }
  return 'Router 状态暂不可用。'
}

function formatTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? '—' : date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

function messageTime(message: ConversationMessageSummary): string {
  return message.created_at ? new Date(message.created_at).toLocaleString('zh-CN') : '—'
}

function eventTitle(event: OrchestrationEventSummary): string {
  const labels: Record<string, string> = {
    plan_created: 'Router 计划已创建', router_plan_generated: 'Router Agent 已生成计划',
    plan_approved: '用户确认任务计划', orchestration_started: '编排开始运行',
    task_assigned: '任务已分配', task_run_started: '成员开始执行任务',
    task_run_finished: '成员执行任务结束', task_state_changed: '任务状态更新',
    task_retried: '任务已重新尝试', orchestration_cancelled: '编排已取消',
    plan_requested: '请求 Router 计划', router_run_submitted: 'Router Run 已入队',
    task_queued_for_worker: '任务已进入 Worker 队列', task_blocked: '任务已阻塞',
  }
  return labels[event.event_type] ?? event.event_type
}

function eventFields(event: OrchestrationEventSummary): Array<{ label: string; value: string }> {
  const payload = event.payload ?? {}
  const labels: Record<string, string> = {
    status: '状态', run_id: 'Run', member_id: '成员', worker_id: 'Worker',
    engine_name: '引擎', worker_pool: 'Worker Pool', error_code: '错误',
    http_status: 'HTTP 状态', provider_error_code: '服务错误码',
    task_count: '任务数', plan_revision: '计划版本', source: '来源',
  }
  return Object.entries(payload)
    .filter(([key, value]) => !['prompt_sha256', 'input_message_id'].includes(key) && value !== null && value !== undefined && value !== '')
    .slice(0, 6)
    .map(([key, value]) => ({
      label: labels[key] ?? key,
      value: typeof value === 'object' ? JSON.stringify(value) : String(value),
    }))
}

export function TeamWorkbench({ fakeUser }: TeamWorkbenchProps) {
  const queryClient = useQueryClient()
  const [selectedTeamKey, setSelectedTeamKey] = useState<string | null>(null)
  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null)
  const [conversationSearch, setConversationSearch] = useState('')
  const [taskInput, setTaskInput] = useState('')
  const [planIntent, setPlanIntent] = useState<'ROUTER_PROPOSE' | 'USER_PLAN_EXECUTE'>('ROUTER_PROPOSE')
  const [dialog, setDialog] = useState<DialogKind>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null)
  const [assignmentMemberId, setAssignmentMemberId] = useState('')
  const [selectedArtifactId, setSelectedArtifactId] = useState<string | null>(null)
  const [selectedReasoningRunId, setSelectedReasoningRunId] = useState<string | null>(null)
  const [deliverySelection, setDeliverySelection] = useState<string[]>([])
  const [deliveryPending, setDeliveryPending] = useState(false)
  const [reasoningPolicyOpen, setReasoningPolicyOpen] = useState(false)
  const [confirmingReasoningDelete, setConfirmingReasoningDelete] = useState(false)

  const teamsQuery = useQuery({ queryKey: ['team-workbench-teams', fakeUser], queryFn: () => listTeams(fakeUser), refetchInterval: 10000 })
  const reasoningPolicyQuery = useQuery({ queryKey: ['team-workbench-reasoning-policy', fakeUser], queryFn: () => getReasoningPolicy(fakeUser) })
  const reasoningPolicyMutation = useMutation({
    mutationFn: (input: { enabled: boolean; retention_days: number; max_bytes: number; redaction_version: string }) => updateReasoningPolicy(input, fakeUser),
    onSuccess: async () => {
      setReasoningPolicyOpen(false)
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-reasoning-policy', fakeUser] })
    },
    onError: (error) => setNotice(error instanceof Error ? `保存思考链策略失败：${error.message}` : '保存思考链策略失败，请重试。'),
  })
  const teams = (teamsQuery.data?.items ?? []).filter((item) => item.status === 'PUBLISHED')
  const selectedTeam = useMemo(() => {
    const key = selectedTeamKey ?? (teams[0] ? `${teams[0].team_id}:${teams[0].version}` : null)
    return teams.find((team) => `${team.team_id}:${team.version}` === key) ?? null
  }, [selectedTeamKey, teams])
  const canManage = teamsQuery.data?.permissions?.can_manage ?? false
  const canOperate = teamsQuery.data?.permissions?.can_operate ?? false
  const detailQuery = useQuery({
    queryKey: ['team-workbench-detail', fakeUser, selectedTeam?.team_id, selectedTeam?.version],
    queryFn: () => getTeam(selectedTeam!.team_id, selectedTeam!.version, fakeUser),
    enabled: Boolean(selectedTeam),
  })
  const team = detailQuery.data ?? selectedTeam
  const conversationsQuery = useQuery({
    queryKey: ['team-workbench-team-conversations', fakeUser, selectedTeam?.team_id],
    queryFn: () => listTeamConversations(selectedTeam!.team_id, fakeUser),
    enabled: Boolean(selectedTeam),
    refetchInterval: 5000,
  })
  const conversationItems = conversationsQuery.data?.items ?? []
  const activeConversationId = conversationItems.some((item) => item.conversation_id === selectedConversationId)
    ? selectedConversationId
    : conversationItems[0]?.conversation_id ?? null
  const activeConversation = conversationItems.find((item) => item.conversation_id === activeConversationId) ?? null
  const conversationTeamQuery = useQuery({
    queryKey: ['team-workbench-conversation-team', fakeUser, activeConversation?.team_id, activeConversation?.team_version],
    queryFn: () => getTeam(activeConversation!.team_id, activeConversation!.team_version, fakeUser),
    enabled: Boolean(activeConversation),
  })
  const conversationTeam = conversationTeamQuery.data ?? (activeConversation?.team_id === team?.team_id && activeConversation?.team_version === team?.version ? team : null)
  const contextTeam = conversationTeam ?? team
  const poolTeamId = activeConversation?.team_id ?? selectedTeam?.team_id
  const poolTeamVersion = activeConversation?.team_version ?? selectedTeam?.version
  const poolQuery = useQuery({
    queryKey: ['team-workbench-pools', fakeUser, poolTeamId, poolTeamVersion],
    queryFn: () => listTeamWorkerPools(poolTeamId!, fakeUser, poolTeamVersion),
    enabled: Boolean(poolTeamId && poolTeamVersion),
    refetchInterval: 5000,
  })
  const activityQuery = useQuery({
    queryKey: ['team-workbench-activity', fakeUser, activeConversationId],
    queryFn: () => getTeamActivity(activeConversationId!, fakeUser),
    enabled: Boolean(activeConversationId),
    refetchInterval: 3000,
  })
  const activeOrchestration = activityQuery.data?.items[0]
  const orchestrationId = typeof activeOrchestration?.orchestration_id === 'string' ? activeOrchestration.orchestration_id : null
  const planRevision = typeof activeOrchestration?.plan_revision === 'number' ? activeOrchestration.plan_revision : 1
  const messagesQuery = useQuery({
    queryKey: ['team-workbench-messages', fakeUser, activeConversationId],
    queryFn: () => getConversationMessages(activeConversationId!, fakeUser),
    enabled: Boolean(activeConversationId),
    refetchInterval: 3000,
  })
  const tasksQuery = useQuery({
    queryKey: ['team-workbench-tasks', fakeUser, orchestrationId],
    queryFn: () => listOrchestrationTasks(orchestrationId!, fakeUser),
    enabled: Boolean(orchestrationId),
    refetchInterval: 3000,
  })
  const orchestrationReasoningQuery = useQuery({
    queryKey: ['team-workbench-reasoning-summary', fakeUser, orchestrationId],
    queryFn: () => getOrchestrationReasoning(orchestrationId!, fakeUser),
    enabled: Boolean(orchestrationId),
    refetchInterval: 3000,
  })
  const eventsQuery = useQuery({
    queryKey: ['team-workbench-events', fakeUser, orchestrationId],
    queryFn: () => listOrchestrationEvents(orchestrationId!, fakeUser),
    enabled: Boolean(orchestrationId),
    refetchInterval: dialog === 'event' ? 3000 : false,
  })
  const artifactsQuery = useQuery({
    queryKey: ['team-workbench-artifacts', fakeUser, orchestrationId],
    queryFn: () => listOrchestrationArtifacts(orchestrationId!, fakeUser),
    enabled: Boolean(orchestrationId),
    refetchInterval: 5000,
  })
  const selectedTask = (tasksQuery.data?.items ?? []).find((task) => task.task_id === selectedTaskId) ?? null
  const selectedArtifact = (artifactsQuery.data?.items ?? []).find((artifact) => artifact.artifact_id === selectedArtifactId) ?? null
  const previewQuery = useQuery({
    queryKey: ['team-workbench-artifact-preview', fakeUser, selectedArtifactId],
    queryFn: () => previewArtifact(selectedArtifactId!, fakeUser),
    enabled: dialog === 'preview' && Boolean(selectedArtifactId),
  })
  const reasoningQuery = useQuery({
    queryKey: ['team-workbench-reasoning', fakeUser, selectedReasoningRunId],
    queryFn: () => getRunReasoning(selectedReasoningRunId!, fakeUser),
    enabled: dialog === 'reasoning' && Boolean(selectedReasoningRunId),
  })
  const deleteReasoningMutation = useMutation({
    mutationFn: () => deleteRunReasoning(selectedReasoningRunId!, fakeUser),
    onSuccess: async () => {
      setConfirmingReasoningDelete(false)
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-reasoning', fakeUser, selectedReasoningRunId] })
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-reasoning-summary', fakeUser, orchestrationId] })
    },
    onError: (error) => setNotice(error instanceof Error ? `删除思考链失败：${error.message}` : '删除思考链失败，请重试。'),
  })
  // Team workbench 只读取员工名称显示；编辑和发布配置由团队管理页面负责。
  const employeesQuery = useQuery({ queryKey: ['team-workbench-employees', fakeUser], queryFn: () => listDigitalEmployees({ limit: 200 }, fakeUser), enabled: Boolean(team) })
  const employees = employeesQuery.data?.items ?? []
  const members = contextTeam?.members ?? []
  const allTasks = tasksQuery.data?.items ?? []
  const messageItems = (messagesQuery.data?.items ?? []).filter((message) => message.source !== 'system')
  const events = eventsQuery.data?.items ?? []
  const artifacts = artifactsQuery.data?.items ?? []
  const orchestrationReasoning = orchestrationReasoningQuery.data?.items ?? []
  const routerReasoning = orchestrationReasoning.find((item) => item.role === 'ROUTER') ?? null
  const status = typeof activeOrchestration?.status === 'string' ? activeOrchestration.status : null
  const taskCounts = useMemo(() => {
    const counts = { total: allTasks.length, ready: 0, running: 0, succeeded: 0, failed: 0, cancelled: 0 }
    allTasks.forEach((task) => {
      if (['PROPOSED', 'READY', 'ASSIGNED'].includes(task.status)) counts.ready += 1
      else if (['CLAIMED', 'RUNNING', 'WAITING_APPROVAL'].includes(task.status)) counts.running += 1
      else if (task.status === 'SUCCEEDED') counts.succeeded += 1
      else if (['FAILED', 'BLOCKED'].includes(task.status)) counts.failed += 1
      else if (['CANCELLED', 'SKIPPED'].includes(task.status)) counts.cancelled += 1
    })
    return counts
  }, [allTasks])

  useEffect(() => {
    setAssignmentMemberId(selectedTask?.assigned_member_id ?? members[0]?.member_id ?? '')
  }, [selectedTask?.task_id, selectedTask?.assigned_member_id, members.length])
  useEffect(() => {
    const dialogs = [...document.querySelectorAll<HTMLDialogElement>('dialog.team-prototype-modal')]
    const closeOnEscape = (event: Event) => {
      event.preventDefault()
      setDialog(null)
    }
    dialogs.forEach((element) => {
      element.addEventListener('cancel', closeOnEscape)
      if (!element.open) {
        if (typeof element.showModal === 'function') {
          try { element.showModal() } catch { element.setAttribute('open', '') }
        } else {
          element.setAttribute('open', '')
        }
      }
    })
    return () => dialogs.forEach((element) => {
      element.removeEventListener('cancel', closeOnEscape)
      if (element.open) {
        try { element.close() } catch { element.removeAttribute('open') }
      }
    })
  }, [dialog, selectedTaskId, selectedArtifactId])



  async function createConversation() {
    if (!team || team.status !== 'PUBLISHED') return
    try {
      const result = await createTeamConversation({ title: `${team.name} · 新对话`, team_id: team.team_id, team_version: team.version }, fakeUser)
      setSelectedConversationId(result.id)
      setNotice('团队对话已创建，成员 Session 已固定到当前发布版本。')
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-team-conversations', fakeUser, team.team_id] })
    } catch (error) {
      setNotice(error instanceof Error ? `创建团队对话失败：${error.message}` : '创建团队对话失败，请检查成员部署和引擎配置。')
    }
  }

  async function submitTeamTask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!activeConversationId || !taskInput.trim() || status === 'PLANNING') return
    try {
      const result = await submitTeamTurn(activeConversationId, { text: taskInput.trim(), idempotency_key: crypto.randomUUID(), plan_intent: planIntent }, fakeUser)
      setTaskInput('')
      setNotice(result.status === 'PLANNING'
        ? planIntent === 'USER_PLAN_EXECUTE'
          ? '你的方案已排队，Router 正在转换任务并校验；通过后会自动启动。'
          : 'Router 计划已排队，正在等待 Runtime Worker 生成计划。'
        : `Router Agent 已生成 ${result.task_count} 个任务，当前计划：${statusLabel(result.status)}。`)
      setPlanIntent('ROUTER_PROPOSE')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] }),
        queryClient.invalidateQueries({ queryKey: ['team-workbench-messages', fakeUser, activeConversationId] }),
      ])
      if (result.status === 'AWAITING_PLAN_APPROVAL') setDialog('plan')
    } catch (error) {
      setNotice(error instanceof Error ? `团队任务提交失败：${error.message}` : '团队任务提交失败，请检查 Router 引擎配置。')
    }
  }

  async function replanCurrentOrchestration() {
    if (!orchestrationId || !canOperate || status === 'PLANNING') return
    try {
      const result = await replanTeamOrchestration(orchestrationId, fakeUser)
      setNotice(result.status === 'PLANNING'
        ? '新的计划草稿已提交，原计划中的运行中任务继续执行。'
        : `新的计划草稿已创建：${statusLabel(result.status)}。`)
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] })
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-messages', fakeUser, activeConversationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `重新规划失败：${error.message}` : '重新规划失败，请检查 Router 配置后重试。')
    }
  }

  async function changeOrchestration(action: 'pause' | 'resume' | 'cancel') {
    if (!orchestrationId) return
    try {
      if (action === 'pause') await pauseTeamOrchestration(orchestrationId, fakeUser)
      else if (action === 'resume') await resumeTeamOrchestration(orchestrationId, fakeUser)
      else await cancelTeamOrchestration(orchestrationId, fakeUser)
      setNotice(action === 'pause' ? '已暂停后续任务派发。' : action === 'resume' ? '已恢复团队任务派发。' : '已取消尚未完成的团队任务。')
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `操作失败：${error.message}` : '操作失败，请重试。')
    }
  }

  async function confirmPlan() {
    if (!orchestrationId) return
    try {
      await approveTeamPlan(orchestrationId, fakeUser)
      setDialog(null)
      setNotice('计划已确认，READY 任务已并行派发给对应成员。')
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `确认计划失败：${error.message}` : '确认计划失败，请重试。')
    }
  }

  async function changeTask(task: OrchestrationTaskSummary, action: 'retry' | 'cancel') {
    try {
      if (action === 'retry') await retryTeamTask(task.task_id, fakeUser)
      else await cancelTeamTask(task.task_id, fakeUser)
      setNotice(action === 'retry' ? '任务已重新排队。' : '已取消该任务。')
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] })
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-tasks', fakeUser, orchestrationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `任务操作失败：${error.message}` : '任务操作失败，请重试。')
    }
  }

  async function assignTask(task: OrchestrationTaskSummary) {
    if (!assignmentMemberId) return
    try {
      await assignTeamTask(task.task_id, assignmentMemberId, fakeUser)
      setNotice('任务已固定分配给所选团队成员。')
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-activity', fakeUser, activeConversationId] })
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-tasks', fakeUser, orchestrationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `分配任务失败：${error.message}` : '分配任务失败，请重试。')
    }
  }

  async function openPreview(artifact: TeamArtifactSummary) {
    setSelectedArtifactId(artifact.artifact_id)
    setDialog('preview')
  }

  async function downloadSelectedArtifact(artifact: TeamArtifactSummary) {
    try {
      const blob = await downloadArtifact(artifact.artifact_id, fakeUser)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = artifact.filename
      link.click()
      URL.revokeObjectURL(url)
      setNotice(`已下载产出物“${artifact.filename}”。`)
    } catch (error) {
      setNotice(error instanceof Error ? `下载失败：${error.message}` : '下载失败，请重试。')
    }
  }

  async function copySelectedTrace() {
    const traceId = selectedTask?.latest_attempt?.trace_id ?? selectedTask?.latest_attempt?.run_id
    if (!traceId) return
    try {
      await navigator.clipboard.writeText(traceId)
      setNotice('Trace 标识已复制。')
    } catch {
      setNotice(`Trace 标识：${traceId}`)
    }
  }

  function addPreviewToDelivery() {
    if (!selectedArtifactId) return
    setDeliverySelection((current) => current.includes(selectedArtifactId) ? current : [...current, selectedArtifactId])
    setDialog('delivery')
  }

  async function deliverSelectedArtifacts() {
    if (!orchestrationId || !deliverySelection.length) return
    setDeliveryPending(true)
    try {
      const idempotencyKey = crypto.randomUUID()
      const bundle = await bundleTeamArtifacts(orchestrationId, { artifact_ids: deliverySelection, channel_name: 'web', idempotency_key: idempotencyKey }, fakeUser)
      await deliverTeamArtifacts(orchestrationId, { artifact_ids: [bundle.artifact_id], channel_name: 'web', idempotency_key: idempotencyKey }, fakeUser)
      setDeliverySelection([])
      setDialog(null)
      setNotice(`已将 ${deliverySelection.length} 个产出物打包并交付到当前 Web 工作台。`)
      await queryClient.invalidateQueries({ queryKey: ['team-workbench-artifacts', fakeUser, orchestrationId] })
    } catch (error) {
      setNotice(error instanceof Error ? `交付失败：${error.message}` : '交付失败，请重试。')
    } finally {
      setDeliveryPending(false)
    }
  }

  const filteredConversations = conversationItems.filter((item) => {
    const query = conversationSearch.toLocaleLowerCase()
    return !query || item.title.toLocaleLowerCase().includes(query) || (item.last_message_preview ?? '').toLocaleLowerCase().includes(query)
  })
  const orchestrationTasks = allTasks
  const currentMemberActivity = members.map((member) => ({
    member,
    task: orchestrationTasks.find((task) => task.assigned_member_id === member.member_id && ['ASSIGNED', 'CLAIMED', 'RUNNING', 'WAITING_APPROVAL'].includes(task.status)) ?? null,
  }))
  const taskStatusText = status ? statusLabel(status) : '等待任务'
  const noticeTitle = activeConversationId ? (status ? `${contextTeam?.name ?? '团队'} · ${taskStatusText}` : '团队对话已就绪') : (team ? '尚无团队对话' : '暂无已发布团队')
  const poolItems = poolQuery.data?.items ?? []
  const availableDeliveryArtifacts = artifacts.filter((artifact) => artifact.status === 'READY')

  return (
    <section className="team-prototype-page" aria-label="团队协作工作台">
      <header className="team-prototype-heading">
        <div><span className="team-prototype-kicker">团队执行 / 群聊工作台</span><h1>Agent 团队群聊</h1><p>路由 Agent 拆分任务，成员在独立引擎队列中并行执行，产出物集中交付。</p></div>
        <div className="team-prototype-heading-actions">
          <label>当前团队<select aria-label="当前团队" value={team ? `${team.team_id}:${team.version}` : ''} onChange={(event) => { setSelectedTeamKey(event.target.value); setSelectedConversationId(null) }} disabled={!teams.length}>
            {!teams.length && <option value="">暂无团队</option>}
            {teams.map((item) => <option key={`${item.team_id}:${item.version}`} value={`${item.team_id}:${item.version}`}>{item.name} · v{item.version} · {statusLabel(item.status)}</option>)}
          </select></label>
          <Link className="team-prototype-heading-link" to="/enterprise/teams">团队管理</Link>
          {reasoningPolicyQuery.data?.can_manage_reasoning && <button type="button" onClick={() => setReasoningPolicyOpen(true)}>思考链策略</button>}
        </div>
      </header>

      <div className="team-prototype-notice"><div><strong>{noticeTitle}</strong><span>{activeConversationId ? (activeOrchestration ? `当前编排 ${orchestrationId} · 计划 v${activeOrchestration.plan_revision} · ${taskCounts.total} 个任务` : '提交任务后由 Router Agent 生成计划，确认后开始执行。') : (team?.status === 'PUBLISHED' ? '创建团队对话后，成员会使用固定的数字员工部署和引擎配置。' : '当前租户没有已发布团队，请先到团队管理配置并发布。')}</span></div><div className="team-prototype-chips"><span>{contextTeam?.orchestration_mode ?? 'HYBRID'} 编排</span>{poolItems.map((pool) => <span key={pool.engine_name} className="team-prototype-pool-chip">{pool.engine_name} · 队列 {pool.queue_depth} · {pool.healthy ? '可用' : '不可用'}</span>)}</div></div>

      {teamsQuery.isLoading && <div className="team-prototype-state">正在读取团队配置…</div>}
      {teamsQuery.isError && <div className="team-prototype-state error"><span>团队配置读取失败。</span><button type="button" onClick={() => void teamsQuery.refetch()}>重试</button></div>}
      {reasoningPolicyQuery.isError && <div className="team-prototype-state error"><span>思考链权限状态读取失败。</span><button type="button" onClick={() => void reasoningPolicyQuery.refetch()}>重试</button></div>}
      {detailQuery.isError && <div className="team-prototype-state error">当前团队版本读取失败，请重试。</div>}
      {poolQuery.isError && <div className="team-prototype-state error"><span>Worker Pool 状态读取失败。</span><button type="button" onClick={() => void poolQuery.refetch()}>重试</button></div>}
      {conversationsQuery.isLoading && team?.status === 'PUBLISHED' && <div className="team-prototype-state">正在读取团队对话…</div>}
      {conversationsQuery.isError && <div className="team-prototype-state error"><span>团队对话读取失败，既有任务和产物仍保存在服务端。</span><button type="button" onClick={() => void conversationsQuery.refetch()}>重试</button></div>}

      <div className="team-prototype-grid">
        <nav className="team-prototype-panel workbench-panel team-prototype-conversations workbench-conversation-panel" aria-label="团队对话列表">
          <div className="team-prototype-panel-heading workbench-panel-heading"><div><span className="workbench-section-kicker">团队对话</span><h2>最近工作</h2></div><button className="workbench-new-button" type="button" onClick={() => void createConversation()} disabled={!canOperate || team?.status !== 'PUBLISHED'}><span aria-hidden="true">＋</span> 新对话</button></div>
          <label className="workbench-search-label" htmlFor="team-workbench-conversation-search">查找对话</label><input id="team-workbench-conversation-search" className="workbench-search" type="search" placeholder="搜索标题或消息" value={conversationSearch} onChange={(event) => setConversationSearch(event.target.value)} />
          <div className="team-prototype-conversation-list workbench-conversation-list">
            {filteredConversations.map((conversation) => <button key={conversation.conversation_id} type="button" className={`workbench-conversation ${activeConversationId === conversation.conversation_id ? 'selected' : ''}`} onClick={() => setSelectedConversationId(conversation.conversation_id)}>
              <span className="workbench-conversation-topline"><strong>{conversation.title}</strong><time>{formatTime(conversation.updated_at)}</time></span><span className="workbench-conversation-preview">{conversation.last_message_preview || `团队 Conversation · ${statusLabel(conversation.status)}`}</span><span className="workbench-conversation-bottomline"><span className={`workbench-status workbench-status-${conversation.status.toLowerCase()}`}><span className="workbench-status-dot" />{statusLabel(conversation.status)}</span><em>TEAM · v{conversation.team_version}</em></span>
            </button>)}
            {!conversationsQuery.isLoading && filteredConversations.length === 0 && <div className="team-prototype-empty">{conversationItems.length ? '没有匹配的团队对话。' : team?.status === 'PUBLISHED' ? '还没有团队对话，点击“新对话”创建。' : '发布团队版本后即可新建团队对话。'}</div>}
          </div>
        </nav>

        <main className="team-prototype-panel workbench-panel team-prototype-timeline workbench-timeline-panel" aria-label="团队群聊时间线">
          <header className="team-prototype-timeline-heading workbench-timeline-heading"><div><span className="workbench-section-kicker">{orchestrationId ? `当前编排 · ${orchestrationId}` : activeConversationId ? '当前团队 Conversation' : '尚未选择团队对话'}</span><h2>{activeConversationId ? activeConversation?.title : '创建一个团队对话开始协作'}</h2><div className="team-prototype-chips"><span>TEAM · v{activeConversation?.team_version ?? team?.version ?? '—'}</span><span>{taskCounts.total} 个任务</span>{activeOrchestration && <span>计划 v{planRevision}</span>}{contextTeam && <span>{contextTeam.approval_mode} · {contextTeam.orchestration_mode}</span>}</div></div><b>● {status ? statusLabel(status) : '就绪'}</b></header>
          {messagesQuery.isLoading && activeConversationId && <div className="team-prototype-loading">正在读取对话消息…</div>}
          {messagesQuery.isError && <div className="team-prototype-state error">对话消息读取失败，请重试。</div>}
          {orchestrationReasoningQuery.isError && activeConversationId && <div className="team-prototype-state error"><span>思考链状态读取失败。</span><button type="button" onClick={() => void orchestrationReasoningQuery.refetch()}>重试</button></div>}
          {activityQuery.isError && <div className="team-prototype-state error"><span>任务与成员活动读取失败。</span><button type="button" onClick={() => void activityQuery.refetch()}>重试</button></div>}
          {tasksQuery.isError && <div className="team-prototype-state error"><span>任务队列读取失败。</span><button type="button" onClick={() => void tasksQuery.refetch()}>重试</button></div>}
          {artifactsQuery.isError && <div className="team-prototype-state error"><span>产物列表读取失败。</span><button type="button" onClick={() => void artifactsQuery.refetch()}>重试</button></div>}
          <div className="team-prototype-events workbench-timeline" role="region" aria-label="团队消息与活动（可滚动）">
            {messageItems.map((message) => {
              const routerMessage = message.source === 'agent' && members.some((member) => member.role === 'ROUTER' && (member.member_id === message.team_member_id || member.employee_id === message.sender_id))
              const senderName = message.source === 'user' ? '你' : employees.find((employee) => employee.id === message.sender_id)?.name ?? members.find((member) => member.member_id === message.team_member_id)?.employee_id ?? message.sender_name ?? '团队成员'
              const routerFailure = routerMessage && /^(Router Agent 执行失败|Router 计划校验失败)/.test(message.text)
              return <article key={message.id} className={`event ${message.source === 'user' ? 'user' : routerMessage ? 'router' : 'task'}`}><span className="marker" aria-hidden="true" /><div><div className="event-meta"><span className="event-label">{senderName}</span><time>{messageTime(message)}</time></div>{routerFailure ? <div className="team-prototype-state error" role="alert">{message.text}</div> : <p>{message.text}</p>}{routerMessage && orchestrationId && <div className="event-actions"><button type="button" onClick={() => setDialog('plan')}>查看任务计划</button>{canOperate && <button type="button" disabled={status === 'PLANNING'} onClick={() => void replanCurrentOrchestration()}>重新规划</button>}</div>}</div></article>
            })}
            {routerReasoning && <article className="event router"><span className="marker" aria-hidden="true" /><div><div className="event-meta"><span className="event-label">Router Agent · 任务拆解</span><time>{formatTime(activeOrchestration?.created_at as string | undefined)}</time></div><p>{routerStatusSummary(status, orchestrationTasks.length)}</p><span className="event-status">{statusLabel(routerReasoning.reasoning_status)}</span><div className="event-actions"><button type="button" onClick={() => { setSelectedReasoningRunId(routerReasoning.run_id); setConfirmingReasoningDelete(false); setDialog('reasoning') }}>查看 Router 思考链</button></div></div></article>}
            {orchestrationTasks.map((task) => {
              const assignedMember = members.find((member) => member.member_id === task.latest_attempt?.member_id || member.member_id === task.assigned_member_id)
              const memberEmployee = employees.find((employee) => employee.id === assignedMember?.employee_id)
              const childReasoning = orchestrationReasoning.find((item) => item.run_id === task.latest_attempt?.run_id)
              const roleLabel = assignedMember?.role === 'FINALIZER' ? 'Finalizer Agent' : assignedMember?.role === 'ROUTER' ? 'Router Agent' : memberEmployee?.name ?? '团队成员'
              return <article key={task.task_id} className={`event ${assignedMember?.role === 'FINALIZER' ? 'finalizer' : 'task'}`}><span className="marker" aria-hidden="true" /><div><div className="event-meta"><span className="event-label">{roleLabel} · {statusLabel(task.status)}</span><time>{formatTime(task.started_at)}</time></div><p>{task.title}{task.error_code ? ` · ${task.error_code}` : ''}</p><div className="task-inline"><strong>{task.client_key} · {statusLabel(task.status)}</strong><span>{task.phase ?? task.latest_attempt?.current_phase ?? '阶段未上报'} · {task.engine_name ?? '等待引擎'} · {task.latest_attempt?.worker_pool ?? '尚未领取'} · Attempt {task.latest_attempt?.attempt_no ?? task.attempt}</span></div>{task.latest_attempt?.run_id && <div className="event-actions"><button type="button" onClick={() => { setSelectedReasoningRunId(task.latest_attempt?.run_id ?? null); setConfirmingReasoningDelete(false); setDialog('reasoning') }}>{childReasoning?.role === 'FINALIZER' ? '查看 Finalizer 思考链' : childReasoning?.role === 'ROUTER' ? '查看 Router 思考链' : '查看成员思考链'}</button></div>}</div></article>
            })}
            {activeConversationId && messageItems.length === 0 && orchestrationTasks.length === 0 && !messagesQuery.isLoading && <div className="team-prototype-empty">这是团队对话的开始，提交一条任务后 Router Agent 会生成执行计划。</div>}
            {events.length > 0 && <details className="workbench-internal-details"><summary>执行详情（{events.length} 条服务端事件）</summary><p className="workbench-internal-intro">按服务端 sequence 展示任务、Worker、Run 和状态变化；隐藏原始 Prompt、哈希和完整内部载荷。</p><div className="workbench-internal-list">{events.slice(-10).map((event) => { const fields = eventFields(event); return <article className="workbench-internal-event" key={event.event_id}><div className="workbench-internal-meta"><strong>{eventTitle(event)}</strong><span>seq {event.sequence} · {formatTime(event.created_at)}</span></div>{fields.length ? <div className="workbench-internal-fields">{fields.map((field) => <span key={field.label}><b>{field.label}</b><code>{field.value}</code></span>)}</div> : <span className="workbench-internal-empty">无附加摘要字段</span>}</article> })}</div></details>}
          </div>
          <form className="team-prototype-composer workbench-composer" onSubmit={submitTeamTask}>
            <label htmlFor="team-plan-intent">方案处理方式</label><select id="team-plan-intent" aria-label="方案处理方式" value={planIntent} onChange={(event) => setPlanIntent(event.target.value as 'ROUTER_PROPOSE' | 'USER_PLAN_EXECUTE')} disabled={!canOperate || status === 'PLANNING'}><option value="ROUTER_PROPOSE">交给 Router 规划 · 确认后执行</option><option value="USER_PLAN_EXECUTE">按我的方案执行 · 校验通过后自动启动</option></select>
            <label htmlFor="team-workbench-message-input">提交任务或执行方案</label><textarea id="team-workbench-message-input" aria-label="提交新的团队任务" value={taskInput} onChange={(event) => setTaskInput(event.target.value)} placeholder={planIntent === 'USER_PLAN_EXECUTE' ? '粘贴你的执行步骤、任务顺序和交付要求…' : '描述要交给团队完成的工作…'} maxLength={65535} rows={3} disabled={!activeConversationId || !canOperate || status === 'CANCELLED' || status === 'PLANNING'} />
            <div className="workbench-composer-footer"><span>{status === 'PLANNING' ? (planIntent === 'USER_PLAN_EXECUTE' ? 'Router 正在把你的方案转换成任务 DAG 并校验；通过后自动启动。' : 'Router 计划正在 Runtime Worker 队列中生成，完成后会显示计划。') : planIntent === 'USER_PLAN_EXECUTE' ? '提交即授权按方案启动；权限与能力校验、高风险工具审批仍生效。' : activeConversationId ? 'Router 生成任务计划后，CONFIRM 模式需先确认。' : '请先创建或选择一个团队对话，再提交新的团队任务。'}</span>{activeConversationId ? <button className="team-prototype-submit-button" type="submit" disabled={!canOperate || !taskInput.trim() || status === 'PLANNING'}>提交团队任务</button> : <button className="team-prototype-submit-button" type="button" disabled={!canOperate || team?.status !== 'PUBLISHED'} onClick={() => void createConversation()}>新建对话</button>}</div>
          </form>
        </main>

        <aside className="team-prototype-panel team-prototype-side" aria-label="团队任务与产出物">
          <header className="team-prototype-side-heading"><div><span>团队执行</span><h2>任务与产出物</h2></div><em>{canOperate ? '可操作' : '只读'}</em></header>
          <div className="team-prototype-stats" aria-label="任务状态统计"><b>{taskCounts.total}<small>全部任务</small></b><b>{taskCounts.ready}<small>待执行</small></b><b>{taskCounts.running}<small>进行中</small></b><b>{taskCounts.succeeded}<small>已完成</small></b><b>{taskCounts.failed}<small>失败</small></b><b>{taskCounts.cancelled}<small>已取消</small></b></div>
          <section className="team-section"><div className="section-title"><strong>团队成员和能力</strong><Link className="link-button" to="/enterprise/teams">管理团队</Link></div><div className="member-list">
            {members.map((member) => {
              const employee = employees.find((item) => item.id === member.employee_id)
              const memberTask = currentMemberActivity.find((activity) => activity.member.member_id === member.member_id)?.task
              const busy = Boolean(memberTask && ['CLAIMED', 'RUNNING', 'WAITING_APPROVAL'].includes(memberTask.status))
              const avatarClass = member.engine_name.toLowerCase().includes('codex') ? 'codex' : 'deepseek'
              return <article className="member-row" key={member.member_id}><span className={`member-avatar ${avatarClass}`}>{(employee?.name ?? member.employee_id).slice(0, 1)}</span><span className="member-name"><strong>{employee?.name ?? member.employee_id}</strong><span>{member.role} · 负载 {busy ? 1 : 0}/{member.max_concurrency}</span><span className={`engine-label ${avatarClass}`}>{member.engine_name}</span><span className="member-runtime-sr">{member.role} · {member.engine_name}</span></span><span className={`health ${busy ? 'busy' : ''}`}><i></i>{busy ? '执行中' : '空闲'}</span></article>
            })}
            {!members.length && <div className="team-prototype-empty">当前草稿尚未添加成员。</div>}
          </div></section>
          <section className="team-section activity-section"><div className="section-title"><strong>成员当前活动</strong><span>实时快照 · {new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}</span></div><div className="activity-list">
            {currentMemberActivity.map(({ member, task }) => {
              const employeeName = employees.find((employee) => employee.id === member.employee_id)?.name ?? member.employee_id
              return <article className={task ? 'activity-row active' : 'activity-row'} key={member.member_id}><div className="activity-top"><strong>{employeeName}{task ? ` · ${task.client_key} ${task.title}` : ''}</strong><span className={`pool-status ${task && ['RUNNING', 'CLAIMED'].includes(task.status) ? 'busy' : ''}`}><i></i>{task ? statusLabel(task.status) : '空闲'}</span></div><div className="activity-phase">{task ? (task.phase ?? task.latest_attempt?.current_phase ?? `${statusLabel(task.status)} · ${task.title}`) : '当前没有认领任务'}</div><div className="activity-meta"><code>{task?.latest_attempt?.worker_pool ?? `${member.engine_name}-pool`}</code><span>·</span><span>{task ? `Attempt ${task.latest_attempt?.attempt_no ?? task.attempt} · Trace ${task.latest_attempt?.trace_id ?? task.latest_attempt?.run_id ?? '等待 Run'}` : '等待派发'}</span></div><div className="activity-actions"><button type="button" disabled={!task} onClick={() => { setSelectedTaskId(task?.task_id ?? null); setDialog('task') }}>查看任务</button><button type="button" disabled={!orchestrationId} onClick={() => { setSelectedTaskId(task?.task_id ?? null); setDialog('event') }}>查看最近事件</button>{task?.latest_attempt?.run_id && <button type="button" onClick={() => { setSelectedReasoningRunId(task.latest_attempt?.run_id ?? null); setDialog('reasoning') }}>查看思考链</button>}</div></article>
            })}
            {!members.length && <div className="team-prototype-empty">团队配置发布后显示成员活动。</div>}
          </div></section>
          <section className="team-section"><div className="section-title"><strong>任务队列</strong><button className="link-button" type="button" onClick={() => setDialog('plan')} disabled={!orchestrationId}>查看计划</button></div><div className="task-list">
            {tasksQuery.isLoading && <div className="team-prototype-loading">正在读取任务队列…</div>}
            {orchestrationTasks.map((task) => <button className={selectedTaskId === task.task_id ? 'task-row selected' : 'task-row'} key={task.task_id} type="button" onClick={() => { setSelectedTaskId(task.task_id); setDialog('task') }}><span className="task-row-top"><strong>{task.client_key} · {task.title}</strong><span className={`task-status ${task.status.toLowerCase()}`}><i></i>{statusLabel(task.status)}</span></span><span className="task-row-meta"><code>{members.find((member) => member.member_id === task.assigned_member_id)?.employee_id ?? '未分配'}</code><span>·</span><span>{task.engine_name ?? '等待引擎'}</span><span>·</span><span>Attempt {task.latest_attempt?.attempt_no ?? task.attempt}</span></span></button>)}
            {!orchestrationTasks.length && !tasksQuery.isLoading && <div className="team-prototype-empty">提交团队任务后，这里显示 Router 计划和真实执行状态。</div>}
          </div></section>
          <section className="team-section"><div className="section-title"><strong>产出物</strong><span>{artifacts.length} 个文件</span></div><div className="artifact-list">
            {artifactsQuery.isLoading && <div className="team-prototype-loading">正在读取产出物…</div>}
            {artifacts.map((artifact) => <div className="artifact-row" key={artifact.artifact_id}><div className="artifact-top"><span className="artifact-icon">文件</span><span className="artifact-body"><strong>{artifact.filename}</strong><span className="artifact-meta">{artifact.source_engine ?? '团队产出'} · {(artifact.size_bytes / 1024).toFixed(1)} KB</span></span><span className={`artifact-state ${artifact.status === 'FAILED' ? 'failed' : artifact.status === 'READY' ? '' : 'pending'}`}>{statusLabel(artifact.status)}</span></div><div className="artifact-actions"><button type="button" onClick={() => void openPreview(artifact)}>预览</button><button type="button" onClick={() => void downloadSelectedArtifact(artifact)}>下载</button><button type="button" disabled={!canManage || artifact.status !== 'READY'} onClick={() => { setDeliverySelection([artifact.artifact_id]); setDialog('delivery') }}>交付</button></div></div>)}
            {!artifacts.length && !artifactsQuery.isLoading && <div className="team-prototype-empty">任务产生的报告、数据和文件会保存在这里。</div>}
          </div></section>
          <footer><button type="button" disabled={!canOperate || !orchestrationId || !['RUNNING', 'READY', 'PAUSED'].includes(status ?? '')} onClick={() => void changeOrchestration(status === 'PAUSED' ? 'resume' : 'pause')}>{status === 'PAUSED' ? '继续团队' : '暂停团队'}</button><button type="button" disabled={!canManage || !availableDeliveryArtifacts.length} onClick={() => { setDeliverySelection(availableDeliveryArtifacts.map((artifact) => artifact.artifact_id)); setDialog('delivery') }}>交付产出物</button></footer>
          {poolItems.map((pool) => <small key={pool.engine_name} className="team-prototype-pool">{pool.engine_name} · 队列 {pool.queue_depth} · 运行中 {pool.active_workers} · Worker {pool.worker_count ?? pool.active_workers}/{pool.max_concurrency} · {pool.healthy ? '可用' : '不可用'}</small>)}
        </aside>
      </div>

      {notice && <div className="team-prototype-feedback" role="status">{notice}</div>}

      <ReasoningPolicyDialog
        open={reasoningPolicyOpen}
        policy={reasoningPolicyQuery.data ?? null}
        busy={reasoningPolicyMutation.isPending}
        onClose={() => setReasoningPolicyOpen(false)}
        onSave={(input) => reasoningPolicyMutation.mutateAsync(input)}
      />

      {dialog === 'plan' && <dialog className="team-prototype-modal" aria-label="任务计划">
        <div className="dialog-head"><div><h2>任务计划 · 计划 v{planRevision}</h2><p>Router Agent 已生成并通过后端校验的任务 DAG；确认后 Scheduler 才会执行 READY 节点。</p></div></div><div className="team-prototype-dialog-context"><span>团队：{team?.name ?? '—'}</span><span>最大并发：{team?.max_concurrency ?? 3}</span><span>路由：{members.find((member) => member.member_id === team?.router_member_id)?.engine_name ?? '—'}</span><span>交付：{team?.delivery_policy ?? 'CONFIRM'}</span></div>
        <div className="team-prototype-plan-list">{orchestrationTasks.map((task, index) => <article key={task.task_id}><span>{index + 1}</span><div><strong>{task.title}</strong><small>{task.depends_on?.length ? `依赖 ${task.depends_on.join('、')}` : '无依赖'} · {statusLabel(task.status)} · {task.required_capabilities?.join('、') || '无额外能力'}</small></div><em>{task.engine_name ?? '自动分配'}</em></article>)}{!orchestrationTasks.length && <div className="team-prototype-empty">当前没有可显示的任务计划。</div>}</div>
        {status === 'AWAITING_PLAN_APPROVAL' && <div className="team-prototype-dialog-actions"><button type="button" onClick={() => setDialog(null)}>稍后确认</button><button type="button" disabled={!canOperate} onClick={() => void confirmPlan()}>确认计划并继续</button></div>}
        {orchestrationId && canOperate && !['SUCCEEDED', 'FAILED', 'PARTIAL_FAILED', 'CANCELLED'].includes(status ?? '') && <div className="team-prototype-dialog-actions"><button type="button" onClick={() => void changeOrchestration('cancel')}>取消编排</button></div>}
        {status !== 'AWAITING_PLAN_APPROVAL' && <footer><button type="button" onClick={() => setDialog(null)}>关闭</button></footer>}
      </dialog>}

      {dialog === 'task' && <dialog className="team-prototype-modal" aria-label={`任务详情${selectedTask ? ` · ${selectedTask.title}` : ''}`}>
        {selectedTask ? <><h2>任务详情 · {selectedTask.title}</h2><div className="team-prototype-detail-grid"><span>任务状态<strong>{statusLabel(selectedTask.status)}</strong></span><span>负责人<strong>{members.find((member) => member.member_id === selectedTask.assigned_member_id)?.employee_id ?? '未分配'}</strong></span><span>执行引擎<strong>{selectedTask.engine_name ?? '等待分配'}</strong></span><span>Worker Pool<strong>{selectedTask.latest_attempt?.worker_pool ?? '尚未领取'}</strong></span><span>依赖关系<strong>{selectedTask.depends_on?.length ? selectedTask.depends_on.join('、') : '无'}</strong></span><span>Attempt / Trace<strong>{selectedTask.latest_attempt ? `${selectedTask.latest_attempt.attempt_no} · ${selectedTask.latest_attempt.trace_id ?? selectedTask.latest_attempt.run_id ?? '等待 Run'}` : '尚未创建'}</strong></span></div>
        <div className="team-prototype-details-box"><strong>{selectedTask.error_code ? `错误：${selectedTask.error_code}` : `当前阶段：${selectedTask.phase ?? selectedTask.latest_attempt?.current_phase ?? statusLabel(selectedTask.status)}`}</strong><p>要求能力：{selectedTask.required_capabilities?.join(' · ') || '无'}；分配来源：{selectedTask.assignment_source ?? '未分配'}。</p></div>{canOperate && ['READY', 'ASSIGNED'].includes(selectedTask.status) && <div className="team-prototype-task-assignment"><label>分配成员<select aria-label="分配成员" value={assignmentMemberId} onChange={(event) => setAssignmentMemberId(event.target.value)}>{members.filter((member) => member.status === 'ACTIVE').map((member) => <option key={member.member_id} value={member.member_id}>{employees.find((employee) => employee.id === member.employee_id)?.name ?? member.employee_id} · {member.engine_name}</option>)}</select></label><button type="button" disabled={!assignmentMemberId} onClick={() => void assignTask(selectedTask)}>分配成员</button></div>}<div className="team-prototype-dialog-actions">{canOperate && selectedTask.status === 'FAILED' && <button type="button" onClick={() => void changeTask(selectedTask, 'retry')}>重试任务</button>}{canOperate && !terminalTaskStatuses.has(selectedTask.status) && <button type="button" onClick={() => void changeTask(selectedTask, 'cancel')}>取消任务</button>}</div></> : <div className="team-prototype-state">正在读取当前任务详情…</div>}<footer><button type="button" onClick={() => setDialog(null)}>关闭</button></footer>
      </dialog>}

      {dialog === 'event' && <dialog className="team-prototype-modal" aria-label="最近事件">
        <h2>最近事件{selectedTask ? ` · ${selectedTask.title}` : ''}</h2><p>事件按服务端 sequence 顺序读取。</p>
        <div className="team-prototype-dialog-context"><span>Task {selectedTask?.client_key ?? orchestrationId ?? '—'} · {selectedTask?.engine_name ?? 'EngineProvider —'}</span><span>Trace {selectedTask?.latest_attempt?.trace_id ?? selectedTask?.latest_attempt?.run_id ?? '—'}</span><span>租户范围：当前租户</span></div>{eventsQuery.isLoading && <div className="team-prototype-loading">正在读取最近事件…</div>}{eventsQuery.isError && <div className="team-prototype-state error"><span>最近事件读取失败。</span><button type="button" onClick={() => void eventsQuery.refetch()}>重试</button></div>}<div className="team-prototype-event-log">{events.filter((event) => !selectedTaskId || event.task_id === selectedTaskId || event.task_id === null).slice(-30).map((event) => <article key={event.event_id}><time>{formatTime(event.created_at)}</time><div><strong>{eventTitle(event)}</strong><span>{JSON.stringify(event.payload)}</span></div><code>seq {event.sequence}</code></article>)}{events.length === 0 && !eventsQuery.isLoading && <div className="team-prototype-empty">当前没有最近事件。</div>}</div><footer><button type="button" onClick={() => setDialog(null)}>关闭</button><button type="button" disabled={!selectedTask?.latest_attempt?.trace_id && !selectedTask?.latest_attempt?.run_id} onClick={() => void copySelectedTrace()}>复制 Trace 标识</button></footer>
      </dialog>}

      {dialog === 'reasoning' && <dialog className="team-prototype-modal" aria-label="团队成员思考链">
        <div className="dialog-head"><div><h2>团队成员思考链</h2><p>{reasoningQuery.data?.view ?? 'USER_SAFE'} · 按子 Run 独立读取</p></div><button className="dialog-close" type="button" onClick={() => setDialog(null)} aria-label="关闭思考链">×</button></div>
        <div className="dialog-body">
          <div className="team-prototype-dialog-context"><span>Run {selectedReasoningRunId ?? '—'}</span><span>租户范围：当前租户</span><span>状态：{reasoningQuery.data?.status ?? '读取中'}</span></div>
          {reasoningQuery.isLoading && <div className="team-prototype-loading">正在读取成员思考链…</div>}
          {reasoningQuery.isError && <div className="team-prototype-state error"><span>成员思考链读取失败。</span><button type="button" onClick={() => void reasoningQuery.refetch()}>重试</button></div>}
          {reasoningQuery.data && <div className="team-prototype-reasoning-content">{reasoningQuery.data.content.length ? reasoningQuery.data.content.map((segment) => <p key={`${segment.sequence}-${segment.event_type}`}><strong>{segment.sequence}.</strong> {segment.text}</p>) : <span>{reasoningQuery.data.status === 'EXPIRED' ? '思考链已过期。' : reasoningQuery.data.status === 'UNAVAILABLE' ? '当前引擎未提供思考链。' : '当前没有可展示的思考正文。'}</span>}{reasoningPolicyQuery.data?.can_manage_reasoning && ['AVAILABLE', 'TRUNCATED'].includes(reasoningQuery.data.status) && (confirmingReasoningDelete ? <div className="team-prototype-reasoning-confirm" role="alert"><span>删除后该 Run 的思考链无法恢复；消息和 Trace 会保留。</span><button type="button" onClick={() => setConfirmingReasoningDelete(false)}>取消</button><button type="button" disabled={deleteReasoningMutation.isPending} onClick={() => deleteReasoningMutation.mutate()}>{deleteReasoningMutation.isPending ? '删除中…' : '确认删除思考链'}</button></div> : <button type="button" className="team-prototype-reasoning-delete" onClick={() => setConfirmingReasoningDelete(true)}>删除思考链</button>)}</div>}
          <footer><button type="button" onClick={() => setDialog(null)}>关闭</button></footer>
        </div>
      </dialog>}

      {dialog === 'preview' && selectedArtifact && <dialog className="team-prototype-modal" aria-label={`产出物预览 · ${selectedArtifact.filename}`}>
        <h2>产出物预览 · {previewQuery.data?.filename ?? selectedArtifact.filename}</h2><p>来源任务 {selectedArtifact.task_id ?? '—'} · EngineProvider {selectedArtifact.source_engine ?? '—'} · SHA-256 {selectedArtifact.content_sha256}</p>
        {previewQuery.isLoading && <div className="team-prototype-loading">正在读取受租户保护的产物正文…</div>}{previewQuery.isError && <div className="team-prototype-state error">产物预览失败，请重试或下载文件。</div>}
        {previewQuery.data && <pre className="team-prototype-artifact-content">{previewQuery.data.content}</pre>}<footer><button type="button" onClick={() => setDialog(null)}>关闭</button><button type="button" onClick={() => void downloadSelectedArtifact(selectedArtifact)}>下载</button><button type="button" onClick={addPreviewToDelivery}>加入交付包</button></footer>
      </dialog>}

      {dialog === 'delivery' && <dialog className="team-prototype-modal" aria-label="交付产出物">
        <div className="dialog-head"><div><h2>交付产出物</h2><p>确认后将选中的 READY 产物打包并交付到当前租户的 Web 工作台。</p></div></div><div className="team-prototype-dialog-context"><span>交付范围：当前租户</span><span>渠道：Web 工作台</span><span>需要确认：是</span></div>
        <div className="team-prototype-delivery-list">{artifacts.map((artifact) => <label key={artifact.artifact_id}><input type="checkbox" disabled={artifact.status !== 'READY'} checked={deliverySelection.includes(artifact.artifact_id)} onChange={(event) => setDeliverySelection((current) => event.target.checked ? [...current, artifact.artifact_id] : current.filter((id) => id !== artifact.artifact_id))} /><span><strong>{artifact.filename}</strong><small>{statusLabel(artifact.status)} · {(artifact.size_bytes / 1024).toFixed(1)} KB</small></span><em>{artifact.status === 'READY' ? '将交付' : '暂缓'}</em></label>)}{!artifacts.length && <div className="team-prototype-empty">当前没有可交付产物。</div>}</div>
        <footer><button type="button" onClick={() => setDialog(null)}>取消</button><button type="button" disabled={!deliverySelection.length || !canManage || deliveryPending} onClick={() => void deliverSelectedArtifacts()}>{deliveryPending ? '正在打包并交付…' : `确认交付 ${deliverySelection.length} 个文件`}</button></footer>
      </dialog>}
    </section>
  )
}
