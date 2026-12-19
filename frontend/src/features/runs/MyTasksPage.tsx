import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, InputNumber, Modal, Spin, Tag, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { cancelRun, getPersonalRunActivity, getPersonalSandboxConcurrency, getPersonalSandboxUsage, listActiveRuns, setPersonalSandboxConcurrency, stopPersonalIdleSandbox, type ActiveRunSummary, type PersonalSandboxUsage } from '../../api/client'
import { useTenantContext } from '../management/TenantContext'

const labels = {
  QUEUED: '排队中',
  STARTING: '启动中',
  RUNNING: '运行中',
  CANCELLING: '正在停止',
}

function displayExpiry(value: string | null) {
  return value ? new Date(value).toLocaleString('zh-CN') : '时间未知'
}

function conversationPath(employee: string, conversation: string) {
  return `/enterprise/employee-chat?employee=${encodeURIComponent(employee)}&conversation=${encodeURIComponent(conversation)}`
}

/** 当前身份的单员工任务入口；切换身份时重建页面，避免保留上个租户的操作状态。 */
export function MyTasksPage() {
  const { fakeUser } = useTenantContext()
  return <PersonalTasks key={fakeUser} fakeUser={fakeUser} />
}

function useTaskGroup(fakeUser: string, group: 'running' | 'queued') {
  return useInfiniteQuery({
    queryKey: ['personal-active-runs', fakeUser, group],
    queryFn: ({ pageParam }) => listActiveRuns({ limit: 20, cursor: pageParam, group }, fakeUser),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    refetchInterval: 10_000,
  })
}

function PersonalTasks({ fakeUser }: { fakeUser: string }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const [selected, setSelected] = useState<ActiveRunSummary | null>(null)
  const [notice, setNotice] = useState<{ type: 'success' | 'info' | 'error'; text: string } | null>(null)
  const [watchId, setWatchId] = useState<string | null>(null)
  const [selectedSandbox, setSelectedSandbox] = useState<PersonalSandboxUsage['idle'][number] | null>(null)
  const [concurrencyDraft, setConcurrencyDraft] = useState<number>(1)
  const running = useTaskGroup(fakeUser, 'running')
  const queued = useTaskGroup(fakeUser, 'queued')
  const concurrency = useQuery({
    queryKey: ['personal-sandbox-concurrency', fakeUser],
    queryFn: () => getPersonalSandboxConcurrency(fakeUser),
    refetchInterval: 10_000,
  })
  useEffect(() => {
    if (concurrency.data) setConcurrencyDraft(concurrency.data.max_concurrent_runs_per_user)
  }, [concurrency.data?.max_concurrent_runs_per_user])
  const saveConcurrency = useMutation({
    mutationFn: (value: number) => setPersonalSandboxConcurrency(value, fakeUser),
    onSuccess: (value) => {
      setConcurrencyDraft(value.max_concurrent_runs_per_user)
      void client.setQueryData(['personal-sandbox-concurrency', fakeUser], value)
      // 偏好更新后槽位摘要必须立即从服务端重读，避免旧 user_slot_limit 留在页面。
      void client.invalidateQueries({ queryKey: ['personal-sandbox-usage', fakeUser] })
      setNotice({ type: 'success', text: '个人并发偏好已保存。' })
    },
    onError: () => setNotice({ type: 'error', text: '并发偏好保存失败；当前任务不受影响。' }),
  })
  const queuedIds = [...new Set(queued.data?.pages.flatMap((page) => page.items.map((row) => row.run_id)) ?? [])].sort()
  const usage = useQuery({
    queryKey: ['personal-sandbox-usage', fakeUser, queuedIds],
    queryFn: async () => {
      // 按接口上限分批，确保加载较早的排队页后仍能显示原因。
      const batches = queuedIds.length
        ? Array.from({ length: Math.ceil(queuedIds.length / 100) }, (_, index) => queuedIds.slice(index * 100, (index + 1) * 100))
        : [[]]
      const pages = await Promise.all(batches.map((ids) => getPersonalSandboxUsage(ids, fakeUser)))
      return { ...pages[0], waiting: pages.flatMap((page) => page.waiting) }
    },
    refetchInterval: 10_000,
  })
  function refresh() {
    void running.refetch()
    void queued.refetch()
    void concurrency.refetch()
    void usage.refetch()
  }
  const watched = useQuery({
    queryKey: ['personal-stopped-run', fakeUser, watchId],
    queryFn: () => getPersonalRunActivity(watchId!, fakeUser),
    enabled: Boolean(watchId),
    refetchInterval: (query) => {
      const status = query.state.data?.status.toUpperCase()
      return status && ['CANCELLED', 'SUCCEEDED', 'FAILED', 'UNKNOWN'].includes(status) ? false : 2_000
    },
  })
  const stop = useMutation({
    mutationFn: (runId: string) => cancelRun(runId, fakeUser),
    onSuccess: (run) => {
      const status = run.status.toUpperCase()
      setSelected(null)
      setWatchId(status === 'CANCELLING' ? run.id : null)
      setNotice(status === 'CANCELLED'
        ? { type: 'success', text: '任务已取消。' }
        : status === 'CANCELLING'
          ? { type: 'info', text: '已请求停止，正在等待执行端确认。' }
          : { type: 'info', text: '任务状态已变化，已刷新列表。' })
      void client.invalidateQueries({ queryKey: ['personal-active-runs', fakeUser] })
      void client.invalidateQueries({ queryKey: ['personal-sandbox-usage', fakeUser] })
      void client.invalidateQueries({ queryKey: ['workbench-conversations', fakeUser] })
    },
    onError: () => {
      setSelected(null)
      setNotice({ type: 'error', text: '停止请求失败，请刷新任务状态后重试。' })
      refresh()
    },
  })
  const stopSandbox = useMutation({
    mutationFn: (id: string) => stopPersonalIdleSandbox(id, fakeUser),
    onSuccess: () => {
      setSelectedSandbox(null)
      setNotice({ type: 'success', text: '空闲沙箱已停止并回收，个人额度已释放。' })
      void client.invalidateQueries({ queryKey: ['personal-sandbox-usage', fakeUser] })
      void client.invalidateQueries({ queryKey: ['personal-active-runs', fakeUser] })
    },
    onError: () => {
      setSelectedSandbox(null)
      setNotice({ type: 'error', text: '沙箱未确认回收，额度仍保留；后台将重试回收。' })
      void usage.refetch()
    },
  })
  const status = watched.data?.status.toUpperCase()
  const finished = watchId && status && ['CANCELLED', 'SUCCEEDED', 'FAILED', 'UNKNOWN'].includes(status)

  return (
    <section className="management-page personal-tasks">
      <div className="personal-tasks-heading">
        <div><Typography.Text className="eyebrow">运行 / 个人任务</Typography.Text>
          <Typography.Title level={2}>我的任务</Typography.Title>
          <Typography.Text type="secondary">查看本人提交的单员工任务。团队任务请前往 <Link to="/enterprise/team-collaboration">团队协作</Link>。</Typography.Text>
        </div>
        <Button onClick={refresh} loading={running.isFetching || queued.isFetching || usage.isFetching}>刷新</Button>
      </div>
      {notice && <Alert type={notice.type} message={notice.text} showIcon />}
      <section className="personal-tasks-group" aria-labelledby="personal-concurrency-title">
        <Typography.Title level={4} id="personal-concurrency-title">我的并发偏好</Typography.Title>
        {concurrency.isLoading && <Spin tip="正在读取个人并发偏好…" />}
        {concurrency.isError && <Alert type="warning" showIcon message="个人并发偏好读取失败。"
          action={<Button onClick={() => void concurrency.refetch()}>重试</Button>} />}
        {concurrency.data && <>
          <div className="workbench-queue-item">
            <div className="workbench-queue-item-main">
              <strong>期望并发 Run 槽位</strong>
              <Typography.Text type="secondary">
                {concurrency.data.provider_concurrency_enabled
                  ? `当前生效上限 ${concurrency.data.effective_limit}。`
                  : '当前 Provider 尚未通过并发隔离验收，保持串行执行。'}
              </Typography.Text>
            </div>
            <div className="personal-tasks-actions">
              <InputNumber aria-label="期望并发 Run 槽位" min={1} max={10}
                value={concurrencyDraft}
                onChange={(value) => setConcurrencyDraft(value ?? 1)}
                disabled={!concurrency.data.provider_concurrency_enabled || concurrency.isFetching}
                style={{ width: 100 }} />
              <Button type="primary" onClick={() => saveConcurrency.mutate(concurrencyDraft)}
                loading={saveConcurrency.isPending}
                disabled={!concurrency.data.provider_concurrency_enabled || concurrency.isFetching}>
                保存偏好
              </Button>
            </div>
          </div>
          {usage.data && <Typography.Text type="secondary">
            当前 Run 槽位 {usage.data.user_active_slots ?? 0} / {usage.data.user_slot_limit ?? concurrency.data.effective_limit}
            {usage.data.slot_waiting_run_ids?.length
              ? ` · ${usage.data.slot_waiting_run_ids.length} 项等待并发槽位`
              : ''}
          </Typography.Text>}
        </>}
      </section>
      {finished && <Alert showIcon type={status === 'UNKNOWN' ? 'warning' : 'info'}
        message={status === 'CANCELLED' ? '执行已取消。' : status === 'UNKNOWN' ? '无法确认执行结果，请联系管理员对账。' : '任务已结束，请查看对话结果。'} />}
      {watchId && watched.isError && <Alert type="warning" message="暂时无法确认停止结果。" action={<Button onClick={() => void watched.refetch()}>重试</Button>} />}
      <section className="personal-tasks-group">
        <Typography.Title level={4}>空闲沙箱</Typography.Title>
        {usage.isLoading && <Spin tip="正在读取沙箱占用…" />}
        {usage.isError && <Alert type="warning" showIcon message="沙箱占用读取失败，状态可能未更新。"
          action={<Button onClick={() => void usage.refetch()}>重试</Button>} />}
        {usage.data && <>
          <Typography.Text type="secondary">个人占用 {usage.data.used} 个。空闲保留的实例仍计入额度。</Typography.Text>
          {!usage.data.idle.length && <div className="workbench-queue-state">当前没有空闲沙箱</div>}
          {usage.data.idle.map((item) => <article className="workbench-queue-item" key={item.id}>
            <div className="workbench-queue-item-main">
              <div className="workbench-queue-item-heading">
                <strong>{item.conversation?.title || '最近使用对话未知'}</strong><Tag color="warning">空闲保留中</Tag>
              </div>
              <div className="workbench-queue-item-meta">
                <span>复用范围：{item.scope_type === 'PER_CONVERSATION' ? '同一对话' : item.scope_type === 'PER_USER' ? '本人' : '单次任务'}</span>
                <span>预计空闲到期：{displayExpiry(item.expires_at)}</span>
              </div>
            </div>
            <div className="personal-tasks-actions">
              {item.conversation && <Button onClick={() => navigate(conversationPath(item.conversation!.employee_id, item.conversation!.id))}>查看对话</Button>}
              <Button danger disabled={stopSandbox.isPending} onClick={() => setSelectedSandbox(item)}>停止沙箱</Button>
            </div>
          </article>)}
        </>}
      </section>
      {([['running', running], ['queued', queued]] as const).map(([group, tasks]) => {
        const rows = tasks.data?.pages.flatMap((page) => page.items) ?? []
        const items = [...new Map(rows.map((row) => [row.run_id, row])).values()]
        return <section className="personal-tasks-group" key={group}>
          <Typography.Title level={4}>{group === 'running' ? '运行中' : '排队中'}</Typography.Title>
          {tasks.isError && <Alert type="error" showIcon message="任务列表读取失败，已有数据可能尚未更新。"
            action={<Button onClick={() => void tasks.refetch()}>重试</Button>} />}
          {tasks.isLoading && <Spin tip="正在读取任务…" />}
          {!tasks.isLoading && !tasks.isError && !items.length && <div className="workbench-queue-state">
            {group === 'running' ? '当前没有运行中的任务' : '当前没有排队任务'}
          </div>}
          <div className="workbench-queue-list">
            {items.map((row) => <article className="workbench-queue-item" key={row.run_id}>
              <div className="workbench-queue-item-main">
                <div className="workbench-queue-item-heading">
                  <strong>{row.conversation_title || row.employee_name}</strong>
                  <Tag color={row.status === 'QUEUED' || row.status === 'CANCELLING' ? 'warning' : 'success'}>
                    {row.status === 'QUEUED'
                      ? row.queued_wait_reason === 'SANDBOX_SLOT_LIMIT_REACHED'
                        ? '等待用户并发槽位'
                        : usage.data?.waiting.some((entry) => entry.run_id === row.run_id)
                        ? '等待沙箱额度'
                        : row.requires_sandbox === false ? '等待 Worker · 无需沙箱' : '等待调度'
                      : labels[row.status]}
                  </Tag>
                </div>
                <div className="workbench-queue-item-meta">
                  <span>数字员工：{row.employee_name}</span>
                  {!row.conversation_id && <span>Session：{row.session_id}</span>}
                  <time dateTime={row.created_at}>提交于 {new Date(row.created_at).toLocaleString('zh-CN')}</time>
                </div>
                {group === 'queued' && usage.data?.waiting.filter((entry) => entry.run_id === row.run_id).map((entry) =>
                  <Typography.Text type="warning" key={entry.run_id}>
                    个人沙箱额度已满（{entry.used} / {entry.limit}），含空闲实例。
                    {entry.next_idle_expires_at && ` 最近空闲到期：${displayExpiry(entry.next_idle_expires_at)}；启动时间以调度为准。`}
                  </Typography.Text>,
                )}
                {group === 'queued' && row.requires_sandbox === false &&
                  <Typography.Text type="secondary">此任务不需要沙箱；正在等待 Worker 领取。</Typography.Text>}
                {group === 'queued' && row.queued_wait_reason === 'SANDBOX_SLOT_LIMIT_REACHED' &&
                  <Typography.Text type="warning">本人并发槽位已占满；当前 Run 保持排队，已有执行不会被中断。</Typography.Text>}
              </div>
              <div className="personal-tasks-actions">
                {row.conversation_id && <Button onClick={() => navigate(conversationPath(row.employee_id, row.conversation_id!))}>查看对话</Button>}
                <Button danger disabled={row.status === 'CANCELLING' || stop.isPending} onClick={() => setSelected(row)}>
                  {row.status === 'QUEUED' ? '取消排队' : row.status === 'CANCELLING' ? '正在停止' : '停止执行'}
                </Button>
              </div>
            </article>)}
          </div>
          {tasks.hasNextPage && <Button onClick={() => void tasks.fetchNextPage()} loading={tasks.isFetchingNextPage}>加载更多</Button>}
        </section>
      })}
      <Modal open={Boolean(selected)} title={selected?.status === 'QUEUED' ? '取消这项排队任务？' : '停止这次执行？'}
        onCancel={() => setSelected(null)} onOk={() => selected && stop.mutate(selected.run_id)}
        okText={selected?.status === 'QUEUED' ? '确认取消' : '确认停止'} cancelText="保留任务"
        confirmLoading={stop.isPending} okButtonProps={{ danger: true }}>
        <p>{selected?.conversation_title || selected?.employee_name}</p>
        <p>{selected?.status === 'QUEUED' ? '任务将不再排队；若已被领取，将请求停止执行。' : '系统将请求停止本次运行。已发生的外部操作不会自动撤销。'}</p>
      </Modal>
      <Modal open={Boolean(selectedSandbox)} title="停止并回收这个空闲沙箱？"
        onCancel={() => setSelectedSandbox(null)} onOk={() => selectedSandbox && stopSandbox.mutate(selectedSandbox.id)}
        okText="停止并回收" cancelText="保留沙箱" confirmLoading={stopSandbox.isPending} okButtonProps={{ danger: true }}>
        <p>{selectedSandbox?.conversation?.title ?? '最近使用对话未知'}</p>
        <p>这会销毁该空闲实例并释放个人额度，不会删除对话或工作区文件。</p>
      </Modal>
    </section>
  )
}
