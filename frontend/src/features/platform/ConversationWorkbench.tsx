import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { Modal } from 'antd'

export type WorkbenchRunStatus =
  | 'QUEUED'
  | 'STARTING'
  | 'RUNNING'
  | 'AWAITING_APPROVAL'
  | 'CANCELLING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'CANCELLED'
  | 'UNKNOWN'

export interface WorkbenchConversation {
  id: string
  title: string
  preview: string
  updatedAt: string
  runStatus?: WorkbenchRunStatus
  pendingApprovalCount?: number
}

export interface WorkbenchQueuedRun {
  runId: string
  sessionId: string
  employeeId: string
  employeeName: string
  conversationId: string | null
  conversationTitle: string | null
  createdAt: string
}

export interface WorkbenchQueueNotice {
  kind: 'success' | 'info' | 'error'
  text: string
}

export interface WorkbenchTimelineEvent {
  id: string
  role: 'user' | 'assistant' | 'tool' | 'run'
  text: string
  label?: string
  toolName?: string
  status?: string
  createdAt?: string
  internal?: boolean
  alert?: boolean
  detail?: string
}

export interface WorkbenchReasoningSegment {
  sequence: number
  event_type: string
  text: string
  created_at?: string | null
}

export interface WorkbenchReasoningPayload {
  run_id: string
  payload_id: string
  status: 'DISABLED' | 'CAPTURING' | 'AVAILABLE' | 'TRUNCATED' | 'UNAVAILABLE' | 'EXPIRED' | 'DELETED'
  view: 'USER_SAFE' | 'ADMIN_DEBUG'
  engine_name?: string | null
  redaction_version: string
  size_bytes: number
  truncated: boolean
  retention_expires_at?: string | null
  content: WorkbenchReasoningSegment[]
}

export interface WorkbenchReasoningPolicy {
  enabled: boolean
  retention_days: number
  max_bytes: number
  redaction_version: string
  encryption_enabled: boolean
  can_manage_reasoning: boolean
}

export interface WorkbenchSnapshot {
  employeeName: string
  employeeVersion: number
  sessionId: string
  skills: string[]
  allowedTools: string[]
  engineName?: string
  executionProfileVersion?: number
  modelRouteAlias?: string
  modelName?: string
  runtimeConfigVersion?: number | null
  workspaceProfileId?: string
  workspaceProfileVersion?: number
  workspaceFileOperations?: string[]
  runtimeProfileSource?: string | null
  runtimeModelRouteSource?: string | null
  runtimeOptions?: {
    reasoning_mode?: 'OFF' | 'AUTO' | 'DEEP'
    reasoning_effort?: 'AUTO' | 'LOW' | 'MEDIUM' | 'HIGH'
    reasoning_budget_tokens?: number | null
    response_verbosity?: 'CONCISE' | 'STANDARD' | 'DETAILED'
    max_output_tokens?: number | null
    max_tool_steps?: number | null
    timeout_seconds?: number | null
  }
}

export interface WorkbenchApprovalPreview {
  toolName: string
  preview: string
  previewSha256: string
  expiresAt: string
  state?: string
}

export interface ConversationWorkbenchProps {
  employeeName?: string
  employeeOptions?: Array<{ id: string; name: string }>
  selectedEmployeeId?: string
  deploymentStatus?: 'ACTIVE' | 'DISABLED' | 'PENDING_CONFIGURATION'
  runtimeConfigVersion?: number | null
  runtimeConfigNotice?: string | null
  conversations?: WorkbenchConversation[]
  selectedConversationId?: string | null
  timeline?: WorkbenchTimelineEvent[]
  reasoning?: WorkbenchReasoningPayload | null
  reasoningLoading?: boolean
  reasoningError?: string | null
  canManageReasoning?: boolean
  reasoningBusy?: boolean
  onDeleteReasoning?: () => void | Promise<unknown>
  onOpenReasoning?: () => void
  onCloseReasoning?: () => void
  onRetryReasoning?: () => void
  reasoningPolicy?: WorkbenchReasoningPolicy | null
  onOpenReasoningPolicy?: () => void
  snapshot?: WorkbenchSnapshot | null
  approval?: WorkbenchApprovalPreview | null
  loading?: boolean
  error?: string | null
  hasMore?: boolean
  submitting?: boolean
  approvalBusy?: boolean
  onEmployeeChange?: (employeeId: string) => void
  onOpenRuntimeConfig?: () => void
  onSelectConversation?: (conversationId: string) => void
  onLoadMore?: () => void
  onNewConversation?: () => void
  onSubmit?: (text: string) => void | Promise<unknown>
  onContinueAsTeam?: () => void | Promise<unknown>
  onApprove?: (previewSha256: string) => void
  onReject?: () => void
  workspaceFiles?: Array<{ file_id: string; filename: string; relative_path: string; mime_type?: string; size_bytes: number; state: string; artifact_id?: string | null; source_run_id?: string | null }>
  workspaceEnabled?: boolean
  workspaceLoading?: boolean
  workspaceError?: string | null
  artifacts?: Array<{ artifact_id: string; filename: string; size_bytes: number; status: string; created_at: string; run_id?: string | null }>
  artifactsLoading?: boolean
  artifactsError?: string | null
  artifactPreview?: { artifact_id: string; filename: string; content: string } | null
  onRetryWorkspace?: () => void
  onPreviewArtifact?: (artifactId: string) => void
  onDownloadArtifact?: (artifactId: string, filename: string) => void
  workspaceCanRestore?: boolean
  onRestoreWorkspaceFile?: (relativePath: string) => void
  hasMoreArtifacts?: boolean
  artifactsLoadingMore?: boolean
  onLoadMoreArtifacts?: () => void
  artifactPreviewLoading?: boolean
  artifactPreviewError?: string | null
  artifactPreviewOpen?: boolean
  currentRunId?: string | null
  onCloseArtifactPreview?: () => void
  onRetryArtifactPreview?: () => void
  queuedRuns?: WorkbenchQueuedRun[]
  queuedRunsTotal?: number
  queuedRunsLoading?: boolean
  queuedRunsError?: string | null
  queuedRunsOpen?: boolean
  queuedRunsHasMore?: boolean
  queuedRunsLoadingMore?: boolean
  cancelingQueuedRunId?: string | null
  queuedRunsNotice?: WorkbenchQueueNotice | null
  onOpenQueuedRuns?: () => void
  onCloseQueuedRuns?: () => void
  onRetryQueuedRuns?: () => void
  onLoadMoreQueuedRuns?: () => void
  onCancelQueuedRun?: (runId: string) => void
}

const statusLabels: Record<WorkbenchRunStatus, string> = {
  QUEUED: '排队中',
  STARTING: '准备运行',
  RUNNING: '执行中',
  AWAITING_APPROVAL: '等待你确认',
  CANCELLING: '正在取消',
  SUCCEEDED: '已完成',
  FAILED: '执行失败',
  CANCELLED: '已取消',
  UNKNOWN: '结果待对账',
}

function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(date)
}

function queuedWaitLabel(value: string): string {
  const createdAt = new Date(value).getTime()
  if (Number.isNaN(createdAt)) return '等待时间未知'
  const minutes = Math.max(0, Math.floor((Date.now() - createdAt) / 60_000))
  return minutes < 1 ? '刚刚排队' : `排队 ${minutes} 分钟`
}

function strategyLabel(snapshot: WorkbenchSnapshot): string {
  const mode = {
    OFF: '关闭思考',
    AUTO: '自动思考',
    DEEP: '深度思考',
  }[snapshot.runtimeOptions?.reasoning_mode ?? 'AUTO']
  const effort = snapshot.runtimeOptions?.reasoning_effort
  const verbosity = {
    CONCISE: '简洁答复',
    STANDARD: '标准答复',
    DETAILED: '详细答复',
  }[snapshot.runtimeOptions?.response_verbosity ?? 'STANDARD']
  return `${mode}${effort && effort !== 'AUTO' ? ` · 强度${effort === 'HIGH' ? '高' : effort === 'MEDIUM' ? '中' : '低'}` : ''} · ${verbosity}`
}

function StatusPill({ status }: { status?: WorkbenchRunStatus }) {
  if (!status) return null
  return (
    <span className={`workbench-status workbench-status-${status.toLowerCase()}`}>
      <span aria-hidden="true" className="workbench-status-dot" />
      {statusLabels[status]}
    </span>
  )
}

function renderAssistantText(
  text: string,
  artifacts: Array<{ artifact_id: string; filename: string; status: string }>,
  onDownloadArtifact?: (artifactId: string, filename: string) => void,
): ReactNode {
  const markdownLink = /\[([^\]]+)\]\(([^)]+)\)/g
  const parts: ReactNode[] = []
  let lastIndex = 0
  for (const match of text.matchAll(markdownLink)) {
    const index = match.index ?? 0
    if (index > lastIndex) parts.push(text.slice(lastIndex, index))
    const linkLabel = match[1].trim()
    const targetFilename = match[2].split(/[?#]/, 1)[0].split('/').pop() ?? ''
    const namedDownload = linkLabel.replace(/^下载[：:]\s*/, '').trim()
    const filename = (namedDownload.includes('.') ? namedDownload : targetFilename).trim()
    const artifact = artifacts.find((item) => item.filename === filename && item.status === 'READY')
    const waitingArtifact = artifacts.find((item) => item.filename === filename)
    parts.push(artifact && onDownloadArtifact
      ? <button key={`${artifact.artifact_id}-${index}`} type="button" className="workbench-inline-download" onClick={() => onDownloadArtifact(artifact.artifact_id, artifact.filename)}>下载：{filename}</button>
      : waitingArtifact
        ? <span key={`unavailable-${index}`} className="workbench-inline-download-unavailable">{linkLabel}（文件尚未就绪或不可用）</span>
        : <span key={`plain-${index}`}>{linkLabel}</span>)
    lastIndex = index + match[0].length
  }
  if (lastIndex < text.length || parts.length === 0) parts.push(text.slice(lastIndex))
  return parts
}

export function ConversationWorkbench({
  employeeName = '选择一名员工',
  employeeOptions = [],
  selectedEmployeeId,
  deploymentStatus,
  runtimeConfigVersion,
  runtimeConfigNotice = null,
  conversations = [],
  selectedConversationId = null,
  timeline = [],
  reasoning = null,
  reasoningLoading = false,
  reasoningError = null,
  canManageReasoning = false,
  reasoningBusy = false,
  onDeleteReasoning,
  onOpenReasoning,
  onCloseReasoning,
  onRetryReasoning,
  reasoningPolicy = null,
  onOpenReasoningPolicy,
  snapshot = null,
  approval = null,
  loading = false,
  error = null,
  hasMore = false,
  submitting = false,
  approvalBusy = false,
  onEmployeeChange,
  onOpenRuntimeConfig,
  onSelectConversation,
  onLoadMore,
  onNewConversation,
  onSubmit,
  onContinueAsTeam,
  onApprove,
  onReject,
  workspaceFiles = [], workspaceEnabled = false, workspaceLoading = false, workspaceError = null,
  artifacts = [], artifactsLoading = false, artifactsError = null, artifactPreview = null,
  onRetryWorkspace, onPreviewArtifact, onDownloadArtifact,
  workspaceCanRestore = false, onRestoreWorkspaceFile,
  hasMoreArtifacts = false, artifactsLoadingMore = false, onLoadMoreArtifacts,
  artifactPreviewLoading = false, artifactPreviewError = null, onCloseArtifactPreview,
  onRetryArtifactPreview, artifactPreviewOpen, currentRunId,
  queuedRuns = [], queuedRunsTotal = 0, queuedRunsLoading = false, queuedRunsError = null,
  queuedRunsOpen = false, queuedRunsHasMore = false, queuedRunsLoadingMore = false,
  cancelingQueuedRunId = null, queuedRunsNotice = null, onOpenQueuedRuns, onCloseQueuedRuns,
  onRetryQueuedRuns, onLoadMoreQueuedRuns, onCancelQueuedRun,
}: ConversationWorkbenchProps) {
  const [searchText, setSearchText] = useState('')
  const [draft, setDraft] = useState('')
  const [reasoningOpenId, setReasoningOpenId] = useState<string | null>(null)
  const [confirmingReasoningDelete, setConfirmingReasoningDelete] = useState(false)
  const [queuedRunToCancel, setQueuedRunToCancel] = useState<WorkbenchQueuedRun | null>(null)
  const selectedConversation = conversations.find(
    (conversation) => conversation.id === selectedConversationId,
  ) ?? null
  const visibleConversations = useMemo(() => {
    const query = searchText.trim().toLocaleLowerCase()
    if (!query) return conversations
    return conversations.filter((conversation) =>
      `${conversation.title} ${conversation.preview}`.toLocaleLowerCase().includes(query),
    )
  }, [conversations, searchText])
  const visibleTimeline = timeline.filter((event) => !event.internal)
  const internalTimeline = timeline.filter((event) => event.internal)
  const internalTimelineGroups: Array<{ event: WorkbenchTimelineEvent; count: number }> = []
  const internalGroupIndexes = new Map<string, number>()
  for (const event of internalTimeline) {
    const signature = JSON.stringify([event.label ?? '', event.status ?? '', event.text, event.detail ?? ''])
    const existingIndex = internalGroupIndexes.get(signature)
    if (existingIndex === undefined) {
      internalGroupIndexes.set(signature, internalTimelineGroups.length)
      internalTimelineGroups.push({ event, count: 1 })
    } else {
      internalTimelineGroups[existingIndex].count += 1
    }
  }
  const latestAssistantEventId = [...visibleTimeline].reverse().find((event) => event.role === 'assistant')?.id
  const currentRunArtifacts = artifacts.filter((artifact) => currentRunId && artifact.run_id === currentRunId)
  const runIsActive = ['QUEUED', 'STARTING', 'RUNNING', 'CANCELLING'].includes(selectedConversation?.runStatus ?? '')
  const hasActiveTool = visibleTimeline.some((event) => event.role === 'tool' && ['进行中', '排队中', '准备运行', '正在取消'].includes(event.status ?? ''))
  const linkedArtifactIds = new Set(
    workspaceFiles.map((file) => file.artifact_id).filter((artifactId): artifactId is string => Boolean(artifactId)),
  )
  const historicalArtifacts = artifacts.filter((artifact) => !linkedArtifactIds.has(artifact.artifact_id))

  const reasoningStatusLabel: Record<NonNullable<WorkbenchReasoningPayload>['status'], string> = {
    DISABLED: '未启用思考链',
    CAPTURING: '正在收集思考链',
    AVAILABLE: '可查看',
    TRUNCATED: '已截断',
    UNAVAILABLE: '当前不可用',
    EXPIRED: '已过期',
    DELETED: '已删除',
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = draft.trim()
    if (!text || !selectedConversation || !onSubmit || submitting) return
    try {
      const result = onSubmit(text)
      if (result && typeof (result as PromiseLike<unknown>).then === 'function') {
        // 网络提交失败时保留草稿，避免用户丢失尚未持久化的任务描述。
        void Promise.resolve(result).then(() => setDraft(''), () => undefined)
      } else {
        setDraft('')
      }
    } catch {
      // 同步失败也保留草稿；错误提示由调用方展示。
    }
  }

  const previewOpen = artifactPreviewOpen ?? Boolean(artifactPreview || artifactPreviewLoading || artifactPreviewError)
  useEffect(() => {
    if (!previewOpen || !onCloseArtifactPreview) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      onCloseArtifactPreview()
    }
    // Ant Design Modal 负责焦点圈定；这个捕获监听确保嵌入工作台和测试环境的 Escape 行为一致。
    document.addEventListener('keydown', closeOnEscape, true)
    return () => document.removeEventListener('keydown', closeOnEscape, true)
  }, [onCloseArtifactPreview, previewOpen])

  return (
    <section className="employee-workbench" aria-label="员工运行工作台">
      <header className="workbench-heading">
        <div>
          <span className="workbench-kicker">员工执行 / 工作台</span>
          <h1>对话工作区</h1>
          <p>任务、工具活动与审批预览在这里连续保存。</p>
        </div>
        <div className="workbench-heading-employee">
          <span>当前员工</span>
          {employeeOptions.length > 0 && onEmployeeChange ? (
            <select
              aria-label="当前员工"
              value={selectedEmployeeId ?? ''}
              onChange={(event) => onEmployeeChange(event.target.value)}
            >
              {employeeOptions.map((employee) => (
                <option key={employee.id} value={employee.id}>{employee.name}</option>
              ))}
            </select>
          ) : (
            <strong>{employeeName}</strong>
          )}
          <div className="workbench-heading-runtime-actions">
            <button
              type="button"
              className="workbench-queue-button"
              onClick={onOpenQueuedRuns}
              disabled={!onOpenQueuedRuns}
              aria-haspopup="dialog"
              aria-expanded={queuedRunsOpen}
              aria-label={`我的排队任务，${queuedRunsTotal} 项`}
            >
              排队任务 <span className="workbench-queue-count">{queuedRunsTotal}</span>
            </button>
            {deploymentStatus === 'PENDING_CONFIGURATION' ? (
              <span className="workbench-config-pending">运行环境待设置</span>
            ) : runtimeConfigVersion ? (
              <span className="workbench-config-revision">配置 v{runtimeConfigVersion}</span>
            ) : null}
            <button type="button" className="workbench-runtime-config-button" onClick={onOpenRuntimeConfig} disabled={!onOpenRuntimeConfig}>
              运行配置
            </button>
            {reasoningPolicy?.can_manage_reasoning && onOpenReasoningPolicy && (
              <button type="button" className="workbench-runtime-config-button" onClick={onOpenReasoningPolicy}>
                思考链策略
              </button>
            )}
          </div>
        </div>
      </header>

      {error && <div className="workbench-page-error" role="alert">{error}</div>}
      {runtimeConfigNotice && <div className="workbench-runtime-config-notice" role="status">{runtimeConfigNotice}</div>}

      <div className="workbench-grid">
        <nav className="workbench-panel workbench-conversation-panel" aria-label="对话列表">
          <div className="workbench-panel-heading">
            <div>
              <span className="workbench-section-kicker">对话</span>
              <h2>最近工作</h2>
            </div>
            <button
              className="workbench-new-button"
              type="button"
              onClick={onNewConversation}
              disabled={!onNewConversation}
            >
              <span aria-hidden="true">＋</span> 新对话
            </button>
          </div>
          <label className="workbench-search-label" htmlFor="workbench-conversation-search">查找对话</label>
          <input
            id="workbench-conversation-search"
            className="workbench-search"
            type="search"
            placeholder="搜索标题或消息"
            value={searchText}
            onChange={(event) => setSearchText(event.target.value)}
          />

          {loading ? (
            <div className="workbench-loading" role="status" aria-label="正在加载对话">
              <span className="workbench-loading-mark" aria-hidden="true" />
              <span>正在读取对话…</span>
            </div>
          ) : visibleConversations.length === 0 ? (
            <div className="workbench-empty-list">
              <span className="workbench-empty-mark" aria-hidden="true">—</span>
              <strong>{searchText ? '没有匹配的对话' : '还没有工作对话'}</strong>
              <span>{searchText ? '试试更短的关键词。' : '选择一名员工并提交任务，工作过程会保存在这里。'}</span>
            </div>
          ) : (
            <div className="workbench-conversation-list">
              {visibleConversations.map((conversation) => {
                const selected = conversation.id === selectedConversationId
                return (
                  <button
                    key={conversation.id}
                    className={selected ? 'workbench-conversation selected' : 'workbench-conversation'}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => onSelectConversation?.(conversation.id)}
                  >
                    <span className="workbench-conversation-topline">
                      <strong>{conversation.title}</strong>
                      <time dateTime={conversation.updatedAt}>{formatTime(conversation.updatedAt)}</time>
                    </span>
                    <span className="workbench-conversation-preview">{conversation.preview || '暂无消息'}</span>
                    <span className="workbench-conversation-bottomline">
                      <StatusPill status={conversation.runStatus} />
                      {(conversation.pendingApprovalCount ?? 0) > 0 && (
                        <span className="workbench-pending-count">
                          待审批 {conversation.pendingApprovalCount}
                        </span>
                      )}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
          {hasMore && (
            <button
              type="button"
              className="workbench-load-more"
              onClick={onLoadMore}
              disabled={loading || !onLoadMore}
            >
              加载更多对话
            </button>
          )}
        </nav>

        <main className="workbench-panel workbench-timeline-panel" aria-label="对话与运行时间线">
          <div className="workbench-timeline-heading">
            <div>
              <span className="workbench-section-kicker">当前任务</span>
              <h2>{selectedConversation?.title ?? '选择一个对话'}</h2>
            </div>
            <StatusPill status={selectedConversation?.runStatus} />
          </div>
          {selectedConversation ? (
            <>
              <div className="workbench-timeline" role="region" aria-label="对话消息与运行事件（可滚动）" aria-live="polite">
                {timeline.length === 0 ? (
                  <div className="workbench-timeline-empty">
                    <span className="workbench-timeline-rule" aria-hidden="true" />
                    <p>从这里继续与员工协作。提交任务后，查询、预览和运行状态会按顺序出现。</p>
                  </div>
                ) : (
                  <>
                  {runIsActive && !hasActiveTool && (
                    <article className="workbench-progress-summary" role="status">
                      <span className="workbench-progress-indicator" aria-hidden="true" />
                      <div><strong>员工正在处理任务</strong><span>完成后会在这里显示结果和生成的文件。</span></div>
                    </article>
                  )}
                  {visibleTimeline.map((event) => (
                    <article
                      key={event.id}
                      className={`workbench-event workbench-event-${event.role}`}
                      data-event-status={event.status}
                      role={event.alert ? 'alert' : undefined}
                    >
                      <span className="workbench-event-marker" aria-hidden="true" />
                      <div className="workbench-event-content">
                        <div className="workbench-event-meta">
                          <span className="workbench-event-label">
                            {event.label ?? (event.role === 'user' ? '你' : event.role === 'assistant' ? employeeName : event.role === 'tool' ? `工具 · ${event.toolName ?? '运行步骤'}` : 'Run 状态')}
                          </span>
                          {event.createdAt && (
                            <time dateTime={event.createdAt}>{formatTime(event.createdAt)}</time>
                          )}
                        </div>
                        <p>{event.role === 'assistant' ? renderAssistantText(event.text, artifacts, onDownloadArtifact) : event.text}</p>
                        {event.status && event.role !== 'tool' && <span className="workbench-event-status">{event.status}</span>}
                        {event.status && event.role === 'tool' && <span className={`workbench-tool-status ${event.status === '成功' ? 'success' : event.status === '失败' ? 'failure' : ''}`}>{event.status}</span>}
                        {event.role === 'assistant' && event.id === latestAssistantEventId && currentRunArtifacts.length > 0 && (
                          <div className="workbench-run-artifacts" aria-label="本轮生成文件">
                            <div className="workbench-run-artifacts-heading"><strong>本轮交付</strong><span>已完成 · {currentRunArtifacts.length} 个文件</span></div>
                            <p>文件已登记在右侧“会话文件”清单；扫描状态和预览/下载操作在那里查看。</p>
                          </div>
                        )}
                        {event.role === 'run' && (event.label?.includes('思考') || event.detail?.includes('reasoning')) && (
                          <div className="workbench-reasoning-inline">
                            <button
                              type="button"
                              className="workbench-reasoning-button"
                              onClick={() => {
                                if (reasoningOpenId === event.id) {
                                  setReasoningOpenId(null)
                                  onCloseReasoning?.()
                                } else {
                                  setReasoningOpenId(event.id)
                                  onOpenReasoning?.()
                                }
                              }}
                              disabled={reasoningLoading}
                            >
                              {reasoningLoading ? '正在读取思考链…' : reasoningOpenId === event.id ? '收起思考链' : '查看思考链'}
                            </button>
                            {reasoningError && <div className="workbench-reasoning-error-row" role="alert"><span>思考链读取失败。</span><button type="button" className="workbench-reasoning-button" onClick={onRetryReasoning} disabled={!onRetryReasoning}>重试</button></div>}
                            {reasoningOpenId === event.id && reasoning && (
                              <div className="workbench-reasoning-content">
                                <div className="workbench-reasoning-meta">
                                  <span>{reasoning.view} · {reasoningStatusLabel[reasoning.status]}</span>
                                  {reasoning.engine_name && <code>{reasoning.engine_name}</code>}
                                </div>
                                {reasoningError && <p className="workbench-reasoning-error">{reasoningError}</p>}
                                {reasoning.content.length ? reasoning.content.map((segment) => (
                                  <p key={`${segment.sequence}-${segment.event_type}`}>
                                    <strong>{segment.sequence}.</strong> {segment.text}
                                  </p>
                                )) : <p className="workbench-reasoning-empty">{reasoningStatusLabel[reasoning.status]}</p>}
                                {canManageReasoning && onDeleteReasoning && ['AVAILABLE', 'TRUNCATED'].includes(reasoning.status) && (
                                  confirmingReasoningDelete ? (
                                    <div className="workbench-reasoning-confirm" role="alert">
                                      <span>删除后该 Run 的思考链无法恢复；消息和 Trace 会保留。</span>
                                      <div>
                                        <button type="button" className="workbench-reasoning-button" onClick={() => setConfirmingReasoningDelete(false)}>取消</button>
                                        <button type="button" className="workbench-reasoning-delete" disabled={reasoningBusy} onClick={() => {
                                          void Promise.resolve(onDeleteReasoning()).then(() => setConfirmingReasoningDelete(false), () => setConfirmingReasoningDelete(false))
                                        }}>{reasoningBusy ? '删除中…' : '确认删除思考链'}</button>
                                      </div>
                                    </div>
                                  ) : (
                                    <button type="button" className="workbench-reasoning-delete" onClick={() => setConfirmingReasoningDelete(true)}>删除思考链</button>
                                  )
                                )}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </article>
                  ))}
                  {(internalTimeline.length > 0 || selectedConversation?.runStatus === 'FAILED') && (
                    <details className="workbench-internal-details">
                      <summary>查看运行日志（{internalTimeline.length} 条）</summary>
                      <p className="workbench-internal-intro">
                        这是本轮的系统运行记录，主要用于排查问题，正常使用无需查看。重复记录不代表员工重复执行任务；工具结果中的详细内容会脱敏显示。
                      </p>
                      {internalTimelineGroups.length === 0 ? (
                        <p className="workbench-internal-empty" role="status">该 Run 尚无可用运行日志；失败原因已显示在对话时间线中。如需进一步排查，请联系管理员。</p>
                      ) : (
                        <div className="workbench-internal-list">
                          {internalTimelineGroups.map(({ event, count }) => (
                            <article
                              key={event.id}
                              className="workbench-internal-event"
                              data-event-status={event.status}
                            >
                              <div className="workbench-internal-meta">
                                <strong>{event.label ?? '其他执行步骤'}{count > 1 && <small className="workbench-internal-repeat">重复 {count} 次</small>}</strong>
                                {event.status
                                  ? <span className="workbench-internal-status">{event.status}</span>
                                  : <span className="workbench-internal-status workbench-internal-status-empty" aria-hidden="true" />}
                                {event.createdAt
                                  ? <time dateTime={event.createdAt}>{formatTime(event.createdAt)}</time>
                                  : <span className="workbench-internal-time-empty" aria-hidden="true" />}
                              </div>
                              <p>{event.text}</p>
                              {event.detail && event.label === '其他执行步骤' && <code>原始事件：{event.detail}</code>}
                              {(event.label?.includes('思考') || event.detail?.includes('reasoning')) && (
                                <div className="workbench-reasoning-inline">
                                  <button
                                    type="button"
                                    className="workbench-reasoning-button"
                                    onClick={() => {
                                      if (reasoningOpenId === event.id) {
                                        setReasoningOpenId(null)
                                        onCloseReasoning?.()
                                      } else {
                                        setReasoningOpenId(event.id)
                                        onOpenReasoning?.()
                                      }
                                    }}
                                    disabled={reasoningLoading}
                                  >
                                    {reasoningLoading ? '正在读取思考链…' : reasoningOpenId === event.id ? '收起思考链' : '查看思考链'}
                                  </button>
                                  {reasoningError && <div className="workbench-reasoning-error-row" role="alert"><span>思考链读取失败。</span><button type="button" className="workbench-reasoning-button" onClick={onRetryReasoning} disabled={!onRetryReasoning}>重试</button></div>}
                                  {reasoningOpenId === event.id && reasoning && <div className="workbench-reasoning-content">
                                    <div className="workbench-reasoning-meta"><span>{reasoning.view} · {reasoningStatusLabel[reasoning.status]}</span>{reasoning.engine_name && <code>{reasoning.engine_name}</code>}</div>
                                    {reasoningError && <p className="workbench-reasoning-error">{reasoningError}</p>}
                                    {reasoning.content.length ? reasoning.content.map((segment) => <p key={`${segment.sequence}-${segment.event_type}`}><strong>{segment.sequence}.</strong> {segment.text}</p>) : <p className="workbench-reasoning-empty">{reasoningStatusLabel[reasoning.status]}</p>}
                                    {canManageReasoning && onDeleteReasoning && ['AVAILABLE', 'TRUNCATED'].includes(reasoning.status) && (
                                      confirmingReasoningDelete ? <div className="workbench-reasoning-confirm" role="alert"><span>删除后该 Run 的思考链无法恢复；消息和 Trace 会保留。</span><div><button type="button" className="workbench-reasoning-button" onClick={() => setConfirmingReasoningDelete(false)}>取消</button><button type="button" className="workbench-reasoning-delete" disabled={reasoningBusy} onClick={() => { void Promise.resolve(onDeleteReasoning()).then(() => setConfirmingReasoningDelete(false), () => setConfirmingReasoningDelete(false)) }}>{reasoningBusy ? '删除中…' : '确认删除思考链'}</button></div></div> : <button type="button" className="workbench-reasoning-delete" onClick={() => setConfirmingReasoningDelete(true)}>删除思考链</button>
                                    )}
                                  </div>}
                                </div>
                              )}
                            </article>
                          ))}
                        </div>
                      )}
                    </details>
                  )}
                  </>
                )}
                {selectedConversation.runStatus === 'UNKNOWN' && (
                  <div className="workbench-unknown-note" role="status">
                    <strong>结果待对账</strong>
                    <span>远端结果尚未确认。请先只读检查 DolphinScheduler，再由管理员完成对账。</span>
                  </div>
                )}
              </div>
              <form className="workbench-composer" onSubmit={submit}>
                <label htmlFor="workbench-message-input">提交任务</label>
                <textarea
                  id="workbench-message-input"
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder="描述你要完成的数仓工作…"
                  rows={3}
                  disabled={submitting}
                />
                <div className="workbench-composer-footer">
                  <span>写操作会先生成预览，确认后才会执行。</span>
                  <button type="submit" disabled={!onSubmit || submitting || !draft.trim()}>
                    {submitting ? '提交中…' : '提交任务'}
                  </button>
                </div>
              </form>
            </>
          ) : (
            <div className="workbench-select-prompt">
              <span aria-hidden="true">◌</span>
              <strong>从左侧选择一段对话</strong>
              <p>员工消息和运行时间线会在这里恢复。</p>
            </div>
          )}
        </main>

        <aside className="workbench-panel workbench-details-panel" aria-label="Run 快照与会话文件">
          <div className="workbench-panel-heading workbench-details-heading">
            <div>
              <span className="workbench-section-kicker">执行上下文</span>
              <h2>本次 Run 快照</h2>
            </div>
            <span className="workbench-lock-mark" aria-label="只读快照">只读</span>
          </div>

          {selectedConversation && <section className="workbench-files" aria-label="会话文件">
            <div className="workbench-files-heading"><div><span className="workbench-section-kicker">当前会话</span><h3>会话文件</h3></div><span>{workspaceFiles.length} 个工作区文件</span></div>
            <p className="workbench-files-boundary">每个文件只列一次。工作区副本可由员工继续编辑；Artifact 是只读交付版本。</p>
            {workspaceLoading && <div className="workbench-details-empty" role="status">正在读取会话文件…</div>}
            {workspaceError && <div className="workbench-file-error" role="alert">{workspaceError}<button type="button" onClick={onRetryWorkspace}>重试</button></div>}
            {!workspaceLoading && !workspaceError && !workspaceEnabled && workspaceFiles.length === 0 && historicalArtifacts.length === 0 && <div className="workbench-details-empty">此员工尚未启用会话文件工作区。</div>}
            {!workspaceLoading && !workspaceError && workspaceEnabled && workspaceFiles.length === 0 && historicalArtifacts.length === 0 && !artifactsLoading && !artifactsError && <div className="workbench-details-empty">当前会话还没有文件。提交任务后，员工生成的文件会显示在这里。</div>}
            <div className="workbench-file-list" aria-label="会话文件列表">{workspaceFiles.map((file) => {
              const artifact = artifacts.find((item) => item.artifact_id === file.artifact_id)
              const extension = file.filename.includes('.') ? file.filename.split('.').pop()?.toUpperCase() ?? 'FILE' : 'FILE'
              const workspaceState = file.state === 'TOMBSTONED'
                ? '已删除，可在恢复期内恢复'
                : file.state === 'GC_PENDING' || file.state === 'DELETED'
                  ? '已超过恢复期'
                  : `${file.source_run_id ? `Run ${file.source_run_id.slice(0, 8)}` : (file.mime_type ?? '工作区文件')} · ${(file.size_bytes / 1024).toFixed(1)} KB`
              return <article key={file.file_id}>
                <span className="workbench-file-type" aria-hidden="true">{extension.slice(0, 5)}</span>
                <div className="workbench-file-summary">
                  <strong title={file.relative_path}>{file.filename}</strong>
                  <small>{workspaceState}</small>
                  {artifact && <small>{artifact.status === 'READY' ? 'Artifact · 扫描通过' : artifact.status === 'SCANNING' ? 'Artifact · 安全扫描中' : `Artifact · ${artifact.status === 'FAILED' ? '扫描失败' : artifact.status}`}</small>}
                  {file.artifact_id && !artifact && <small>Artifact 版本状态读取中</small>}
                </div>
                {file.state === 'TOMBSTONED' && workspaceCanRestore && <button type="button" onClick={() => onRestoreWorkspaceFile?.(file.relative_path)}>请员工恢复</button>}
                {artifact?.status === 'SCANNING' && <span className="workbench-artifact-state">扫描中</span>}
                {artifact?.status === 'READY' && <><button type="button" onClick={() => onPreviewArtifact?.(artifact.artifact_id)}>预览</button><button type="button" onClick={() => onDownloadArtifact?.(artifact.artifact_id, file.filename)}>下载</button></>}
                {file.state === 'ACTIVE' && !file.artifact_id && <span className="workbench-artifact-state">等待收集</span>}
              </article>
            })}</div>
            {artifactsLoading && <div className="workbench-details-empty" role="status">正在读取交付版本…</div>}
            {artifactsError && <div className="workbench-file-error" role="alert">{artifactsError}<button type="button" onClick={onRetryWorkspace}>重试</button></div>}
            {historicalArtifacts.length > 0 && <details className="workbench-artifact-history">
              <summary>历史交付版本（{historicalArtifacts.length}）</summary>
              <div className="workbench-file-list" aria-label="历史交付版本列表">{historicalArtifacts.map((artifact) => <article key={artifact.artifact_id}>
                <div className="workbench-file-summary"><strong title={artifact.filename}>{artifact.filename}</strong><small>{artifact.run_id ? `Run ${artifact.run_id.slice(0, 8)}` : '会话交付版本'} · {artifact.status === 'READY' ? '扫描通过' : artifact.status === 'FAILED' ? '扫描失败' : artifact.status === 'SCANNING' ? '安全扫描中' : artifact.status}</small></div>
                <span className={`workbench-artifact-state ${artifact.status.toLowerCase()}`}>{artifact.status === 'READY' ? '可用' : artifact.status === 'FAILED' ? '失败' : '处理中'}</span>
                {artifact.status === 'READY' && <><button type="button" onClick={() => onPreviewArtifact?.(artifact.artifact_id)}>预览</button><button type="button" onClick={() => onDownloadArtifact?.(artifact.artifact_id, artifact.filename)}>下载</button></>}
              </article>)}</div>
            </details>}
            {hasMoreArtifacts && <button type="button" className="workbench-files-more" onClick={onLoadMoreArtifacts} disabled={artifactsLoadingMore}>{artifactsLoadingMore ? '正在加载…' : '加载更多版本'}</button>}
          </section>}
          {snapshot ? (
            <div className="workbench-snapshot">
              <div className="workbench-snapshot-employee">
                <span>数字员工</span>
                <strong>{snapshot.employeeName}</strong>
                <code>版本 {snapshot.employeeVersion}</code>
              </div>
              <div className="workbench-snapshot-row">
                <span>Session</span>
                <code>{snapshot.sessionId}</code>
              </div>
              {(snapshot.engineName || snapshot.modelName || snapshot.runtimeConfigVersion) && (
                <div className="workbench-snapshot-row workbench-snapshot-runtime">
                  <span>运行配置来源</span>
                  <strong>引擎 · {snapshot.engineName ?? '未记录'}{snapshot.executionProfileVersion ? ` · Profile v${snapshot.executionProfileVersion}` : ''}</strong>
                  <small>{snapshot.runtimeProfileSource ?? '来源未知'}{snapshot.runtimeConfigVersion ? ` · Deployment v${snapshot.runtimeConfigVersion}` : ''}</small>
                  <strong>模型 · {snapshot.modelRouteAlias ?? snapshot.modelName ?? '未记录'}</strong>
                  <small>{snapshot.runtimeModelRouteSource ?? '来源未知'}</small>
                </div>
              )}
              <div className="workbench-snapshot-row workbench-snapshot-strategy">
                <span>回答策略</span>
                <strong>{strategyLabel(snapshot)}</strong>
                <small>推理预算：{snapshot.runtimeOptions?.reasoning_budget_tokens ? `${snapshot.runtimeOptions.reasoning_budget_tokens.toLocaleString()} token` : '自动'} · 最大工具步骤：{snapshot.runtimeOptions?.max_tool_steps ?? 20}</small>
              </div>
              {snapshot.workspaceProfileId && <div className="workbench-snapshot-row">
                <span>会话文件策略</span>
                <strong>{snapshot.workspaceProfileId} · v{snapshot.workspaceProfileVersion ?? 1}</strong>
                <small>本 Run 权限：{(snapshot.workspaceFileOperations ?? []).map((operation) => ({ read: '读取', create: '创建', edit: '编辑', delete: '删除' })[operation] ?? operation).join(' / ') || '无'}</small>
              </div>}
              {reasoning && (
                <div className="workbench-snapshot-row workbench-snapshot-reasoning">
                  <span>思考链</span>
                  <strong>{reasoning.view} · {reasoningStatusLabel[reasoning.status]}</strong>
                  <small>{reasoning.truncated ? '超过单 Run 上限，正文已截断。' : `脱敏规则 ${reasoning.redaction_version}`}</small>
                </div>
              )}
              <div className="workbench-snapshot-section">
                <span>Skill 指令</span>
                {snapshot.skills.length ? (
                  <ul>{snapshot.skills.map((skill) => <li key={skill}>{skill}</li>)}</ul>
                ) : <p>本次未绑定 Skill。</p>}
              </div>
              <div className="workbench-snapshot-section">
                <span>可用工具</span>
                {snapshot.allowedTools.length ? (
                  <ul>{snapshot.allowedTools.map((tool) => <li key={tool}><code>{tool}</code></li>)}</ul>
                ) : <p>本次未开放工具。</p>}
              </div>
            </div>
          ) : (
            <div className="workbench-details-empty">选择对话后查看固定员工版本、Skill 和工具权限。</div>
          )}
          {selectedConversation && onContinueAsTeam && (
            <button type="button" className="workbench-runtime-config-button" onClick={onContinueAsTeam}>
              以团队协作继续
            </button>
          )}





          {approval && selectedConversation?.runStatus === 'AWAITING_APPROVAL' && (
            <section className="workbench-approval" aria-labelledby="workbench-approval-title">
              <span className="workbench-approval-kicker">
                {approval.state && approval.state.toUpperCase() !== 'PENDING'
                  ? '已确认，等待 Worker 执行'
                  : '需要你的确认'}
              </span>
              <h3 id="workbench-approval-title">{approval.toolName}</h3>
              <p className="workbench-approval-preview">{approval.preview}</p>
              <div className="workbench-approval-digest">
                <span>预览摘要</span>
                <code>{approval.previewSha256.slice(0, 16)}…</code>
              </div>
              <time dateTime={approval.expiresAt}>有效至 {formatTime(approval.expiresAt)}</time>
              <div className="workbench-approval-actions">
                <button
                  type="button"
                  className="workbench-approve-button"
                  onClick={() => onApprove?.(approval.previewSha256)}
                  disabled={!onApprove || approvalBusy || Boolean(approval.state && approval.state.toUpperCase() !== 'PENDING')}
                >
                  确认此预览
                </button>
                <button
                  type="button"
                  className="workbench-reject-button"
                  onClick={onReject}
                  disabled={!onReject || approvalBusy || Boolean(approval.state && approval.state.toUpperCase() !== 'PENDING')}
                >
                  拒绝此预览
                </button>
              </div>
            </section>
          )}
        </aside>
      </div>
      <Modal
        className="workbench-queued-runs-modal"
        open={queuedRunsOpen}
        title="我的排队任务"
        width={760}
        centered
        destroyOnHidden
        keyboard
        onCancel={onCloseQueuedRuns}
        footer={null}
      >
        <div className="workbench-queue-context">
          <span>当前租户 · 仅显示你提交的单员工任务</span>
          <span>团队编排请前往“团队协作”</span>
        </div>
        {queuedRunsNotice && (
          <div className={`workbench-queue-notice workbench-queue-notice-${queuedRunsNotice.kind}`} role="status">
            {queuedRunsNotice.text}
          </div>
        )}
        {queuedRunsError && (
          <div className="workbench-queue-error" role="alert">
            <span>排队列表读取失败；当前列表可能尚未更新。</span>
            <button type="button" onClick={onRetryQueuedRuns} disabled={!onRetryQueuedRuns}>重试</button>
          </div>
        )}
        {queuedRunsLoading && queuedRuns.length === 0 ? (
          <div className="workbench-queue-state" role="status">正在读取排队任务…</div>
        ) : queuedRuns.length === 0 ? (
          queuedRunsError ? null : (
            <div className="workbench-queue-state">
              <strong>当前没有排队任务</strong>
              <span>新提交的任务会显示在这里。</span>
            </div>
          )
        ) : (
          <div className="workbench-queue-list" role="list" aria-label="本人排队 Run">
            {queuedRuns.map((run) => (
              <article key={run.runId} className="workbench-queue-item" role="listitem">
                <div className="workbench-queue-item-main">
                  <div className="workbench-queue-item-heading">
                    <strong>{run.conversationTitle || run.employeeName}</strong>
                    <span className="workbench-queue-status">排队中 · {queuedWaitLabel(run.createdAt)}</span>
                  </div>
                  <div className="workbench-queue-item-meta">
                    <span>数字员工：{run.employeeName}</span>
                    {run.conversationTitle
                      ? <span>对话：{run.conversationTitle}</span>
                      : <span>Session：{run.sessionId}</span>}
                    <time dateTime={run.createdAt}>提交于 {formatTime(run.createdAt)}</time>
                  </div>
                </div>
                <button
                  type="button"
                  className="workbench-queue-cancel"
                  onClick={() => setQueuedRunToCancel(run)}
                  disabled={!onCancelQueuedRun || Boolean(cancelingQueuedRunId)}
                >
                  {cancelingQueuedRunId === run.runId ? '正在取消…' : '取消排队'}
                </button>
              </article>
            ))}
          </div>
        )}
        {queuedRunsHasMore && (
          <button
            type="button"
            className="workbench-queue-more"
            onClick={onLoadMoreQueuedRuns}
            disabled={queuedRunsLoadingMore || !onLoadMoreQueuedRuns}
          >
            {queuedRunsLoadingMore ? '正在加载…' : '加载更多排队任务'}
          </button>
        )}
        <p className="workbench-queue-footnote">取消确认前任务仍会排队。若 Worker 已领取，系统会显示“正在取消”或最新状态。</p>
      </Modal>
      <Modal
        className="workbench-queue-cancel-modal"
        open={Boolean(queuedRunToCancel)}
        title="取消这项排队任务？"
        centered
        destroyOnHidden
        keyboard
        onCancel={() => setQueuedRunToCancel(null)}
        footer={(
          <div className="workbench-queue-confirm-actions">
            <button type="button" onClick={() => setQueuedRunToCancel(null)}>保留任务</button>
            <button
              type="button"
              className="workbench-queue-cancel-confirm"
              disabled={!queuedRunToCancel || !onCancelQueuedRun || Boolean(cancelingQueuedRunId)}
              onClick={() => {
                if (!queuedRunToCancel || !onCancelQueuedRun) return
                onCancelQueuedRun(queuedRunToCancel.runId)
                setQueuedRunToCancel(null)
              }}
            >
              确认取消
            </button>
          </div>
        )}
      >
        <p className="workbench-queue-confirm-copy">
          {queuedRunToCancel ? `“${queuedRunToCancel.conversationTitle || queuedRunToCancel.employeeName}”` : '该任务'}将不再等待 Worker 执行。
          如果任务在确认前已被领取，系统会按“正在取消”状态继续处理并显示最新结果。
        </p>
      </Modal>
      <Modal
        className="workbench-artifact-preview-modal"
        open={previewOpen}
        title={artifactPreview?.filename ?? 'Artifact 预览'}
        width={960}
        centered
        destroyOnHidden
        keyboard
        onCancel={onCloseArtifactPreview}
        footer={(
          <div className="workbench-preview-footer">
            {artifactPreview && <button type="button" onClick={() => onDownloadArtifact?.(artifactPreview.artifact_id, artifactPreview.filename)}>下载</button>}
            <button type="button" onClick={onCloseArtifactPreview}>关闭</button>
          </div>
        )}
      >
        {artifactPreviewLoading && <div className="workbench-details-empty" role="status">正在读取只读预览…</div>}
        {artifactPreviewError && <div className="workbench-file-error" role="alert">{artifactPreviewError}<button type="button" onClick={onRetryArtifactPreview}>重试</button></div>}
        {artifactPreview && <pre className="workbench-preview-content">{artifactPreview.content}</pre>}
      </Modal>
    </section>
  )
}
