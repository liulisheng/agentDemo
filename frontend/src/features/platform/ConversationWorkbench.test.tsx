import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import type { ComponentType } from 'react'

import { ChatWorkspace } from './PlatformPages'

type Status = 'QUEUED' | 'RUNNING' | 'AWAITING_APPROVAL' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED' | 'UNKNOWN'

type WorkbenchProps = {
  conversations?: Array<{
    id: string
    title: string
    preview: string
    updatedAt: string
    runStatus?: Status
    pendingApprovalCount?: number
  }>
  selectedConversationId?: string | null
  timeline?: Array<{
    id: string
    role: 'user' | 'assistant' | 'tool' | 'run'
    text: string
    label?: string
    toolName?: string
    status?: string
    createdAt?: string
    internal?: boolean
    detail?: string
  }>
  reasoning?: {
    run_id: string
    payload_id: string
    status: 'DISABLED' | 'CAPTURING' | 'AVAILABLE' | 'TRUNCATED' | 'UNAVAILABLE' | 'EXPIRED' | 'DELETED'
    view: 'USER_SAFE' | 'ADMIN_DEBUG'
    engine_name?: string | null
    redaction_version: string
    size_bytes: number
    truncated: boolean
    retention_expires_at?: string | null
    content: Array<{ sequence: number; event_type: string; text: string; created_at?: string | null }>
  } | null
  canManageReasoning?: boolean
  onDeleteReasoning?: () => void | Promise<unknown>
  snapshot?: {
    employeeName: string
    employeeVersion: number
    sessionId: string
    skills: string[]
    allowedTools: string[]
    runtimeOptions?: {
      reasoning_mode?: 'OFF' | 'AUTO' | 'DEEP'
      reasoning_effort?: 'AUTO' | 'LOW' | 'MEDIUM' | 'HIGH'
      reasoning_budget_tokens?: number | null
      response_verbosity?: 'CONCISE' | 'STANDARD' | 'DETAILED'
      max_tool_steps?: number | null
    }
  }
  approval?: { toolName: string; preview: string; previewSha256: string; expiresAt: string; state?: string }
  loading?: boolean
  error?: string | null
  hasMore?: boolean
  submitting?: boolean
  onSelectConversation?: (id: string) => void
  onLoadMore?: () => void
  onNewConversation?: () => void
  onSubmit?: (text: string) => void
  onApprove?: (previewSha256: string) => void
  onReject?: () => void
  workspaceFiles?: Array<{ file_id: string; filename: string; relative_path: string; mime_type?: string; size_bytes: number; state: string; artifact_id?: string | null; source_run_id?: string | null }>
  workspaceEnabled?: boolean
  workspaceLoading?: boolean
  workspaceError?: string | null
  artifacts?: Array<{ artifact_id: string; filename: string; size_bytes: number; status: string; created_at: string; run_id?: string | null }>
  artifactsLoading?: boolean
  artifactsError?: string | null
  onRetryWorkspace?: () => void
  artifactPreviewOpen?: boolean
  currentRunId?: string | null
  onPreviewArtifact?: (artifactId: string) => void
  onDownloadArtifact?: (artifactId: string, filename: string) => void
}

const Workbench = ChatWorkspace as unknown as ComponentType<WorkbenchProps>

const conversation = {
  id: 'conv-1',
  title: 'ODS 到 DWD 工作流',
  preview: '查询项目与数据源，再生成离线预览。',
  updatedAt: '2026-11-19T08:30:00Z',
  runStatus: 'AWAITING_APPROVAL' as const,
  pendingApprovalCount: 1,
}

const snapshot = {
  employeeName: '海豚调度数仓开发',
  employeeVersion: 3,
  sessionId: 'session-1',
  skills: ['数仓建模', 'DolphinScheduler 工作流'],
  allowedTools: ['projects_list', 'workflow_preview'],
}

test('workbench selects conversations and requests the next stable page', async () => {
  const user = userEvent.setup()
  const onSelectConversation = vi.fn()
  const onLoadMore = vi.fn()

  render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      timeline={[
        { id: 'msg-1', role: 'user', text: '生成 ODS 到 DWD 工作流', createdAt: '2026-11-19T08:12:00Z' },
        { id: 'tool-1', role: 'tool', toolName: 'projects_list', text: '读取到 3 个项目。', status: '已完成' },
        { id: 'run-1', role: 'run', text: 'Run #3 开始执行。', status: 'RUNNING' },
      ]}
      snapshot={snapshot}
      hasMore
      onSelectConversation={onSelectConversation}
      onLoadMore={onLoadMore}
    />,
  )

  expect(screen.getByRole('navigation', { name: '对话列表' })).toBeInTheDocument()
  expect(screen.getByRole('main', { name: '对话与运行时间线' })).toBeInTheDocument()
  expect(screen.getByRole('complementary', { name: 'Run 快照与会话文件' })).toBeInTheDocument()
  expect(screen.getAllByText('ODS 到 DWD 工作流').length).toBeGreaterThanOrEqual(2)
  expect(screen.getByText('版本 3')).toBeInTheDocument()
  expect(screen.getByText('工具 · projects_list')).toBeInTheDocument()
  expect(screen.getByText('Run 状态')).toBeInTheDocument()
  expect(document.querySelector('time[datetime="2026-11-19T08:12:00Z"]')).toBeInTheDocument()
  expect(screen.getByText(/2026\/11\/19 16:12:00/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: /ODS 到 DWD 工作流/ }))
  await user.click(screen.getByRole('button', { name: '加载更多对话' }))
  expect(onSelectConversation).toHaveBeenCalledWith('conv-1')
  expect(onLoadMore).toHaveBeenCalledOnce()
})

test('keeps the conversation usable when workspace lists fail and exposes retry', async () => {
  const onRetryWorkspace = vi.fn()
  const user = userEvent.setup()
  render(<Workbench
    conversations={[conversation]}
    selectedConversationId="conv-1"
    timeline={[{ id: 'message-1', role: 'assistant', text: '对话内容仍然可用。' }]}
    workspaceEnabled
    workspaceError="会话工作区读取失败，请重试。"
    artifactsError="交付产物读取失败，请重试。"
    onRetryWorkspace={onRetryWorkspace}
  />)

  expect(screen.getByText('对话内容仍然可用。')).toBeInTheDocument()
  expect(screen.getByText('会话工作区读取失败，请重试。')).toHaveAttribute('role', 'alert')
  expect(screen.getByText('交付产物读取失败，请重试。')).toHaveAttribute('role', 'alert')
  await user.click(screen.getAllByRole('button', { name: '重试' })[0])
  expect(onRetryWorkspace).toHaveBeenCalledOnce()
})

test('a read-only participant sees one linked file row and cannot request file restoration', () => {
  render(<Workbench
    conversations={[conversation]}
    selectedConversationId="conv-1"
    workspaceEnabled
    workspaceFiles={[{ file_id: 'file-1', filename: 'report.md', relative_path: 'report.md', size_bytes: 128, state: 'TOMBSTONED', artifact_id: 'artifact-1' }]}
    artifacts={[{ artifact_id: 'artifact-1', filename: 'report.md', size_bytes: 128, status: 'READY', created_at: '2026-12-01T00:00:00Z' }]}
    onPreviewArtifact={vi.fn()}
    onDownloadArtifact={vi.fn()}
  />)

  expect(screen.getAllByText('report.md')).toHaveLength(1)
  expect(screen.queryByText(/历史交付版本/)).not.toBeInTheDocument()
  expect(screen.getByText('已删除，可在恢复期内恢复')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '请员工恢复' })).not.toBeInTheDocument()
  const row = screen.getByText('report.md').closest('article')!
  expect(within(row).getByRole('button', { name: '预览' })).toBeInTheDocument()
  expect(within(row).getByRole('button', { name: '下载' })).toBeInTheDocument()
})

test('shows one current progress summary while a run is active without user-facing tool events', () => {
  render(<Workbench
    conversations={[{ ...conversation, runStatus: 'RUNNING' }]}
    selectedConversationId="conv-1"
    timeline={[
      { id: 'model-1', role: 'run', label: '模型处理', text: '员工正在分析任务。', internal: true },
      { id: 'context-1', role: 'run', label: '上下文准备', text: '正在整理上下文。', internal: true },
    ]}
  />)

  expect(screen.getByRole('status')).toHaveTextContent('员工正在处理任务')
  expect(screen.queryByText('模型处理')).not.toBeVisible()
  expect(screen.queryByText('上下文准备')).not.toBeVisible()
  expect(screen.getByRole('complementary', { name: 'Run 快照与会话文件' })).toBeInTheDocument()
})

test('attaches current Run Artifact summary and actions to the employee result', () => {
  const onPreviewArtifact = vi.fn()
  const onDownloadArtifact = vi.fn()
  render(<Workbench
    conversations={[conversation]}
    selectedConversationId="conv-1"
    currentRunId="run-1"
    timeline={[{ id: 'answer-1', role: 'assistant', text: '已完成文件整理。' }]}
    artifacts={[{ artifact_id: 'artifact-1', filename: 'report.md', size_bytes: 2048, status: 'READY', created_at: '2026-12-01T00:00:00Z', run_id: 'run-1' }]}
    onPreviewArtifact={onPreviewArtifact}
    onDownloadArtifact={onDownloadArtifact}
  />)
  expect(screen.getByText('本轮交付')).toBeInTheDocument()
  expect(screen.getByText(/1 个文件/)).toBeInTheDocument()
  expect(screen.getByText('文件已登记在右侧“会话文件”清单；扫描状态和预览/下载操作在那里查看。')).toBeInTheDocument()
})

test('workbench presents purposeful empty, loading, and failure states', () => {
  const { rerender } = render(<Workbench conversations={[]} />)
  expect(screen.getByText('还没有工作对话')).toBeInTheDocument()
  expect(screen.getByText('选择一名员工并提交任务，工作过程会保存在这里。')).toBeInTheDocument()

  rerender(<Workbench conversations={[]} loading />)
  expect(screen.getByRole('status', { name: '正在加载对话' })).toBeInTheDocument()

  rerender(<Workbench conversations={[]} error="列表暂时不可用" />)
  expect(screen.getByRole('alert')).toHaveTextContent('列表暂时不可用')
})

test('collapses internal runtime events and explains them in Chinese on demand', async () => {
  const user = userEvent.setup()
  render(
    <Workbench
      conversations={[{ ...conversation, runStatus: 'SUCCEEDED', pendingApprovalCount: 0 }]}
      selectedConversationId="conv-1"
      timeline={[
        { id: 'message-1', role: 'user', text: '帮我列出有哪些工作流' },
        {
          id: 'tool-1', role: 'tool', label: '工具调用', toolName: 'projects_list',
          text: '已读取 DolphinScheduler 项目列表。', status: '成功',
        },
        {
          id: 'internal-1', role: 'run', text: '会话已创建或恢复。',
          label: '会话准备', status: '已启动', internal: true,
        },
        {
          id: 'internal-2', role: 'run', text: 'Harness 正在整理模型请求上下文。',
          label: '模型请求准备', detail: 'request/context', status: '已完成', internal: true,
        },
        { id: 'answer-1', role: 'assistant', text: '项目 AgentDemo Acceptance 有 1 个工作流。' },
      ]}
    />,
  )

  expect(screen.getByText('帮我列出有哪些工作流')).toBeInTheDocument()
  expect(screen.getByText('已读取 DolphinScheduler 项目列表。')).toBeInTheDocument()
  expect(screen.getByText('项目 AgentDemo Acceptance 有 1 个工作流。')).toBeInTheDocument()
  const details = screen.getByText('查看运行日志（2 条）')
  expect(screen.getByText('会话已创建或恢复。')).not.toBeVisible()

  await user.click(details)

  expect(screen.getByText('会话已创建或恢复。')).toBeInTheDocument()
  expect(screen.getByText('Harness 正在整理模型请求上下文。')).toBeInTheDocument()
  expect(screen.getByText('模型请求准备')).toBeInTheDocument()
  expect(screen.queryByText('request/context')).not.toBeInTheDocument()
})

test('approval preview exposes explicit actions and UNKNOWN never offers retry', async () => {
  const user = userEvent.setup()
  const onApprove = vi.fn()
  const onReject = vi.fn()

  const { rerender } = render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      snapshot={snapshot}
      approval={{
        toolName: 'workflow_create',
        preview: '将创建 2 节点 OFFLINE 工作流。',
        previewSha256: 'a'.repeat(64),
        expiresAt: '2026-11-19T09:00:00Z',
      }}
      onApprove={onApprove}
      onReject={onReject}
    />,
  )

  expect(screen.getAllByText('等待你确认')).toHaveLength(2)
  expect(screen.getByText('将创建 2 节点 OFFLINE 工作流。')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '确认此预览' }))
  await user.click(screen.getByRole('button', { name: '拒绝此预览' }))
  expect(onApprove).toHaveBeenCalledWith('a'.repeat(64))
  expect(onReject).toHaveBeenCalledOnce()

  rerender(
    <Workbench
      conversations={[{ ...conversation, runStatus: 'UNKNOWN', pendingApprovalCount: 0 }]}
      selectedConversationId="conv-1"
      snapshot={snapshot}
    />,
  )
  expect(screen.getAllByText('结果待对账').length).toBeGreaterThanOrEqual(2)
  expect(screen.queryByRole('button', { name: /重试/ })).not.toBeInTheDocument()
})

test('shows the answer strategy in the Run snapshot and thinking phase in the timeline', () => {
  render(
    <Workbench
      conversations={[{ ...conversation, runStatus: 'RUNNING', pendingApprovalCount: 0 }]}
      selectedConversationId="conv-1"
      snapshot={{
        ...snapshot,
        runtimeOptions: {
          reasoning_mode: 'DEEP',
          reasoning_effort: 'HIGH',
          response_verbosity: 'STANDARD',
          reasoning_budget_tokens: 8192,
          max_tool_steps: 20,
        },
      }}
      timeline={[{
        id: 'thinking-1',
        role: 'run',
        label: '思考中',
        text: '正在整理任务约束。可按权限查看脱敏思考链。',
        status: '进行中',
      }]}
    />,
  )

  expect(screen.getByText('深度思考 · 强度高 · 标准答复')).toBeInTheDocument()
  expect(screen.getByText('推理预算：8,192 token · 最大工具步骤：20')).toBeInTheDocument()
  expect(screen.getByText('思考中')).toBeInTheDocument()
  expect(screen.getByText('正在整理任务约束。可按权限查看脱敏思考链。')).toBeInTheDocument()
})

test('participant can read a user-safe reasoning chain without administrator controls', async () => {
  const user = userEvent.setup()
  render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      timeline={[{ id: 'thinking-1', role: 'run', label: '思考中', detail: 'reasoning_started', text: '正在分析任务。' }]}
      reasoning={{ run_id: 'run-1', payload_id: 'payload-1', status: 'AVAILABLE', view: 'USER_SAFE', redaction_version: 'USER_SAFE_V1', size_bytes: 24, truncated: false, content: [{ sequence: 1, event_type: 'reasoning/message', text: '正在确认数据范围。' }] }}
      canManageReasoning={false}
    />,
  )

  await user.click(screen.getByRole('button', { name: '查看思考链' }))
  expect(screen.getByText('正在确认数据范围。')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '删除思考链' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '思考链策略' })).not.toBeInTheDocument()
})

test('administrator must confirm before deleting a reasoning chain', async () => {
  const user = userEvent.setup()
  const onDeleteReasoning = vi.fn().mockResolvedValue(undefined)
  render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      timeline={[{ id: 'thinking-1', role: 'run', label: '思考中', detail: 'reasoning_started', text: '正在分析任务。' }]}
      reasoning={{ run_id: 'run-1', payload_id: 'payload-1', status: 'AVAILABLE', view: 'ADMIN_DEBUG', redaction_version: 'USER_SAFE_V1', size_bytes: 24, truncated: false, content: [{ sequence: 1, event_type: 'reasoning/message', text: '正在确认数据范围。' }] }}
      canManageReasoning
      onDeleteReasoning={onDeleteReasoning}
    />,
  )
  await user.click(screen.getByRole('button', { name: '查看思考链' }))
  await user.click(screen.getByRole('button', { name: '删除思考链' }))
  expect(screen.getByRole('alert')).toHaveTextContent('消息和 Trace 会保留')
  await user.click(screen.getByRole('button', { name: '确认删除思考链' }))
  expect(onDeleteReasoning).toHaveBeenCalledOnce()
})

test('narrow viewport keeps all three workbench regions available', () => {
  const previousWidth = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 390 })
  window.dispatchEvent(new Event('resize'))
  try {
    render(
      <Workbench
        conversations={[conversation]}
        selectedConversationId="conv-1"
        timeline={[]}
        snapshot={snapshot}
      />,
    )
    expect(screen.getByRole('navigation', { name: '对话列表' })).toBeInTheDocument()
    expect(screen.getByRole('main', { name: '对话与运行时间线' })).toBeInTheDocument()
    expect(screen.getByRole('complementary', { name: 'Run 快照与会话文件' })).toBeInTheDocument()
  } finally {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: previousWidth })
    window.dispatchEvent(new Event('resize'))
  }
})

test('keeps a failed submission draft so the user can correct or retry it', async () => {
  const user = userEvent.setup()
  const onSubmit = vi.fn().mockRejectedValue(new Error('暂时无法提交'))
  render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      onSubmit={onSubmit}
    />,
  )

  const input = screen.getByLabelText('提交任务')
  await user.type(input, '生成订单明细表')
  await user.click(screen.getByRole('button', { name: '提交任务' }))

  await waitFor(() => expect(onSubmit).toHaveBeenCalledWith('生成订单明细表'))
  expect(input).toHaveValue('生成订单明细表')
})

test('shows an approved preview as waiting for execution and disables further decisions', () => {
  render(
    <Workbench
      conversations={[conversation]}
      selectedConversationId="conv-1"
      approval={{
        toolName: 'workflow_create',
        preview: '将创建 2 节点 OFFLINE 工作流。',
        previewSha256: 'a'.repeat(64),
        expiresAt: '2026-11-19T09:00:00Z',
        state: 'APPROVED',
      }}
      onApprove={() => undefined}
      onReject={() => undefined}
    />,
  )

  expect(screen.getByText('已确认，等待 Worker 执行')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '确认此预览' })).toBeDisabled()
  expect(screen.getByRole('button', { name: '拒绝此预览' })).toBeDisabled()
})
