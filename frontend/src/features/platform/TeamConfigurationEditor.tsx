import { useEffect, useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Checkbox, Col, Empty, InputNumber, Modal, Row, Select, Space, Spin, Tag, Typography, message } from 'antd'
import { Link } from 'react-router-dom'

import {
  addTeamMember,
  forkTeamRevision,
  getDeploymentRuntimeConfig,
  getEffectiveEngineProfileDefault,
  getEffectiveModelRouteDefault,
  listDeployments,
  listDigitalEmployees,
  listEngineProviders,
  listExecutionProfileVersions,
  listModelRoutes,
  publishTeam,
  removeTeamMember,
  updateTeamPolicy,
  updateTeamRoles,
} from '../../api/client'
import type { TeamMemberSummary, TeamVersionSummary } from '../../api/client'

const { Paragraph, Text, Title } = Typography

interface TeamConfigurationEditorProps {
  /** 当前选中的不可变团队版本或草稿。 */
  team: TeamVersionSummary
  /** 当前团队下可见的所有版本，供精确切换与历史浏览。 */
  teamVersions: TeamVersionSummary[]
  fakeUser: string
  canManage: boolean
  onChanged: () => Promise<void>
  onSelectVersion: (team: TeamVersionSummary) => void
}

function versionKey(team: TeamVersionSummary): string {
  return `${team.team_id}:${team.version}`
}

function versionStatusLabel(status: string): string {
  if (status === 'PUBLISHED') return '已发布'
  if (status === 'DRAFT') return '草稿'
  return '历史版本'
}

function handleTabNavigation(event: KeyboardEvent<HTMLButtonElement>) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  const tabs = [...(event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]') ?? [])]
  const currentIndex = tabs.indexOf(event.currentTarget)
  if (currentIndex < 0 || !tabs.length) return
  const nextIndex = event.key === 'Home'
    ? 0
    : event.key === 'End'
      ? tabs.length - 1
      : (currentIndex + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length
  event.preventDefault()
  tabs[nextIndex].focus()
  tabs[nextIndex].click()
}

/** 团队草稿配置编辑器；运行工作台与管理页共用同一配置入口。 */
export function TeamConfigurationEditor({ team, teamVersions, fakeUser, canManage, onChanged, onSelectVersion }: TeamConfigurationEditorProps) {
  const queryClient = useQueryClient()
  const editable = canManage && team.status === 'DRAFT'
  const [orchestrationMode, setOrchestrationMode] = useState<'USER' | 'ROUTER' | 'HYBRID'>('HYBRID')
  const [approvalMode, setApprovalMode] = useState<'CONFIRM' | 'AUTO' | 'MANUAL'>('CONFIRM')
  const [deliveryPolicy, setDeliveryPolicy] = useState<'CONFIRM' | 'ATTACHMENTS' | 'MANUAL'>('CONFIRM')
  const [maxConcurrency, setMaxConcurrency] = useState(3)
  const [routerMemberId, setRouterMemberId] = useState('')
  const [finalizerMemberId, setFinalizerMemberId] = useState('')
  const [selectedDeploymentId, setSelectedDeploymentId] = useState('')
  const [memberRole, setMemberRole] = useState<'MEMBER' | 'ROUTER' | 'FINALIZER'>('MEMBER')
  const [memberConcurrency, setMemberConcurrency] = useState(1)
  const [memberCapabilities, setMemberCapabilities] = useState<string[]>([])
  const [addMemberOpen, setAddMemberOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [runtimeHelpOpen, setRuntimeHelpOpen] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [activeSection, setActiveSection] = useState<'members' | 'policy' | 'versions'>('members')

  useEffect(() => {
    setOrchestrationMode((team.orchestration_mode as 'USER' | 'ROUTER' | 'HYBRID') || 'HYBRID')
    setApprovalMode((team.approval_mode as 'CONFIRM' | 'AUTO' | 'MANUAL') || 'CONFIRM')
    setDeliveryPolicy(team.delivery_policy ?? 'CONFIRM')
    setMaxConcurrency(team.max_concurrency ?? 3)
    setRouterMemberId(team.router_member_id ?? '')
    setFinalizerMemberId(team.finalizer_member_id ?? '')
  }, [team.team_id, team.version, team.orchestration_mode, team.approval_mode, team.delivery_policy, team.max_concurrency, team.router_member_id, team.finalizer_member_id])

  const employeesQuery = useQuery({
    queryKey: ['team-management-employees', fakeUser],
    queryFn: () => listDigitalEmployees({ limit: 200 }, fakeUser),
  })
  const deploymentsQuery = useQuery({
    queryKey: ['team-management-deployments', fakeUser],
    queryFn: () => listDeployments({ status: 'ACTIVE', limit: 200 }, fakeUser),
    enabled: editable,
  })
  const providersQuery = useQuery({
    queryKey: ['team-management-engine-providers', fakeUser],
    queryFn: () => listEngineProviders(fakeUser),
  })
  const profilesDefaultQuery = useQuery({
    queryKey: ['team-management-effective-profile', fakeUser],
    queryFn: () => getEffectiveEngineProfileDefault(fakeUser),
    enabled: editable,
  })
  const routesDefaultQuery = useQuery({
    queryKey: ['team-management-effective-route', fakeUser],
    queryFn: () => getEffectiveModelRouteDefault(fakeUser),
  })
  const routesQuery = useQuery({
    queryKey: ['team-management-model-routes', fakeUser],
    queryFn: () => listModelRoutes(fakeUser),
  })
  const deployments = deploymentsQuery.data?.items ?? []
  const selectedDeployment = deployments.find((item) => item.id === selectedDeploymentId) ?? deployments[0] ?? null
  useEffect(() => {
    if (!selectedDeploymentId && deployments.length) setSelectedDeploymentId(deployments[0].id)
  }, [deployments, selectedDeploymentId])

  const runtimeConfigQuery = useQuery({
    queryKey: ['team-management-deployment-runtime', fakeUser, selectedDeployment?.id],
    queryFn: () => getDeploymentRuntimeConfig(selectedDeployment!.id, fakeUser),
    enabled: editable && Boolean(selectedDeployment),
  })
  const runtimeRevision = runtimeConfigQuery.data?.revision
  const profileId = runtimeRevision?.mode === 'OVERRIDE' && runtimeRevision.execution_profile_id
    ? runtimeRevision.execution_profile_id
    : profilesDefaultQuery.data?.profile?.profile_id
  const profileVersion = runtimeRevision?.mode === 'OVERRIDE' && runtimeRevision.execution_profile_version
    ? runtimeRevision.execution_profile_version
    : profilesDefaultQuery.data?.profile?.version
  const profileVersionsQuery = useQuery({
    queryKey: ['team-management-profile-versions', fakeUser, profileId],
    queryFn: () => listExecutionProfileVersions(profileId!, fakeUser),
    enabled: editable && Boolean(profileId),
  })
  const executionProfile = profileVersionsQuery.data?.items.find((item) => item.id === profileId && item.version === profileVersion) ?? null
  const selectedEngine = providersQuery.data?.items.find((item) => item.engine_name === executionProfile?.engine_name) ?? null
  const modelRouteId = runtimeRevision?.mode === 'OVERRIDE' && runtimeRevision.model_route_id
    ? runtimeRevision.model_route_id
    : routesDefaultQuery.data?.route?.route_id ?? null
  const selectedModelRoute = routesQuery.data?.items.find((item) => item.route_id === modelRouteId) ?? null
  const providerForSelection = providersQuery.data?.items.find((item) => item.engine_name === executionProfile?.engine_name) ?? null
  const routeSource = runtimeRevision?.mode === 'OVERRIDE' && runtimeRevision.model_route_id
    ? 'Deployment 覆盖'
    : routesDefaultQuery.data?.source ?? '无有效默认路由'
  const activeMembers = team.members ?? []
  const versionPresentationStatus = team.status === 'DRAFT'
    ? (editable ? '草稿可编辑' : '草稿只读')
    : team.status === 'PUBLISHED' ? '已发布只读' : '历史版本只读'
  const employeeById = useMemo(() => new Map((employeesQuery.data?.items ?? []).map((employee) => [employee.id, employee])), [employeesQuery.data?.items])
  const activeMemberOptions = activeMembers.filter((member) => member.status === 'ACTIVE').map((member) => ({
    value: member.member_id,
    label: `${employeeById.get(member.employee_id)?.name ?? member.employee_id} · ${member.engine_name}`,
  }))
  const selectedEngineCapabilities = Object.entries(selectedEngine?.capabilities ?? {}).filter(([, enabled]) => enabled).map(([name]) => name)
  const isLoading = employeesQuery.isLoading || providersQuery.isLoading || routesQuery.isLoading || (editable && (deploymentsQuery.isLoading || profilesDefaultQuery.isLoading || routesDefaultQuery.isLoading || runtimeConfigQuery.isLoading || profileVersionsQuery.isLoading))
  const queryError = [employeesQuery.error, providersQuery.error, routesQuery.error, deploymentsQuery.error, profilesDefaultQuery.error, routesDefaultQuery.error, runtimeConfigQuery.error, profileVersionsQuery.error].find(Boolean)
  const policyDirty = editable && (
    orchestrationMode !== ((team.orchestration_mode as 'USER' | 'ROUTER' | 'HYBRID') || 'HYBRID')
    || approvalMode !== ((team.approval_mode as 'CONFIRM' | 'AUTO' | 'MANUAL') || 'CONFIRM')
    || deliveryPolicy !== (team.delivery_policy ?? 'CONFIRM')
    || maxConcurrency !== (team.max_concurrency ?? 3)
    || routerMemberId !== (team.router_member_id ?? '')
    || finalizerMemberId !== (team.finalizer_member_id ?? '')
  )

  useEffect(() => {
    setMemberCapabilities(selectedEngineCapabilities)
  // Provider capabilities change only when the resolved engine changes.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedEngine?.engine_name])

  async function savePolicy() {
    if (!editable) return
    setBusy(true)
    try {
      await updateTeamPolicy(team.team_id, team.version, { orchestration_mode: orchestrationMode, approval_mode: approvalMode, max_concurrency: maxConcurrency, delivery_policy: deliveryPolicy }, fakeUser)
      if (routerMemberId && finalizerMemberId && routerMemberId !== finalizerMemberId) {
        await updateTeamRoles(team.team_id, team.version, { router_member_id: routerMemberId, finalizer_member_id: finalizerMemberId }, fakeUser)
      }
      await onChanged()
      setActionError(null)
      message.success('团队策略已保存到当前草稿')
    } catch (error) {
      const detail = error instanceof Error ? error.message : '保存团队策略失败，请重试'
      setActionError(detail)
      message.error(detail)
    } finally {
      setBusy(false)
    }
  }

  function resetPolicyChanges() {
    setOrchestrationMode((team.orchestration_mode as 'USER' | 'ROUTER' | 'HYBRID') || 'HYBRID')
    setApprovalMode((team.approval_mode as 'CONFIRM' | 'AUTO' | 'MANUAL') || 'CONFIRM')
    setDeliveryPolicy(team.delivery_policy ?? 'CONFIRM')
    setMaxConcurrency(team.max_concurrency ?? 3)
    setRouterMemberId(team.router_member_id ?? '')
    setFinalizerMemberId(team.finalizer_member_id ?? '')
    setActionError(null)
  }

  async function addMember() {
    if (!editable || !selectedDeployment || !executionProfile || !selectedEngine) return
    setBusy(true)
    try {
      await addTeamMember(team.team_id, team.version, {
        employee_id: selectedDeployment.employee_id,
        employee_version: selectedDeployment.version,
        deployment_id: selectedDeployment.id,
        role: memberRole,
        engine_name: executionProfile.engine_name,
        model_route_id: modelRouteId,
        capabilities: memberCapabilities,
        max_concurrency: memberConcurrency,
      }, fakeUser)
      await onChanged()
      setAddMemberOpen(false)
      setActionError(null)
      message.success('数字员工已添加到团队草稿')
    } catch (error) {
      const detail = error instanceof Error ? error.message : '添加团队成员失败，请重试'
      setActionError(detail)
      message.error(detail)
    } finally {
      setBusy(false)
    }
  }

  async function removeMember(member: TeamMemberSummary) {
    if (!editable) return
    setBusy(true)
    try {
      await removeTeamMember(team.team_id, team.version, member.member_id, fakeUser)
      await onChanged()
      setActionError(null)
      message.success('成员已从当前草稿移除')
    } catch (error) {
      const detail = error instanceof Error ? error.message : '移除成员失败，请重试'
      setActionError(detail)
      message.error(detail)
    } finally {
      setBusy(false)
    }
  }

  async function publish() {
    if (!editable || !routerMemberId || !finalizerMemberId || routerMemberId === finalizerMemberId) return
    setBusy(true)
    try {
      await updateTeamPolicy(team.team_id, team.version, { orchestration_mode: orchestrationMode, approval_mode: approvalMode, max_concurrency: maxConcurrency, delivery_policy: deliveryPolicy }, fakeUser)
      if (routerMemberId && finalizerMemberId && routerMemberId !== finalizerMemberId) {
        await updateTeamRoles(team.team_id, team.version, { router_member_id: routerMemberId, finalizer_member_id: finalizerMemberId }, fakeUser)
      }
      const published = await publishTeam(team.team_id, team.version, fakeUser)
      await onChanged()
      onSelectVersion(published)
      setActionError(null)
      message.success(`团队版本 v${published.version} 已发布`)
    } catch (error) {
      const detail = error instanceof Error ? error.message : '发布团队失败，请检查成员和运行配置'
      setActionError(detail)
      message.error(detail)
    } finally {
      setBusy(false)
    }
  }

  async function createNextDraft() {
    if (!canManage || team.status !== 'PUBLISHED') return
    setBusy(true)
    try {
      const draft = await forkTeamRevision(team.team_id, team.version, fakeUser)
      await onChanged()
      onSelectVersion(draft)
      setActionError(null)
      message.success(`已创建草稿 v${draft.version}`)
    } catch (error) {
      const detail = error instanceof Error ? error.message : '创建团队草稿失败，请重试'
      setActionError(detail)
      message.error(detail)
    } finally {
      setBusy(false)
    }
  }

  if (isLoading) return <div className="team-management-state"><Spin /><Text>正在读取团队与运行配置…</Text></div>
  if (queryError) {
    return <Alert type="error" showIcon message="团队配置读取失败" description={queryError instanceof Error ? queryError.message : '当前团队版本未发生变化，请重试。'} action={<Button onClick={() => { void Promise.all([employeesQuery.refetch(), providersQuery.refetch(), routesQuery.refetch(), deploymentsQuery.refetch(), profilesDefaultQuery.refetch(), routesDefaultQuery.refetch(), runtimeConfigQuery.refetch(), profileVersionsQuery.refetch()]) }}>重试</Button>} />
  }

  const versionOptions = teamVersions.map((version) => ({
    value: `${version.team_id}:${version.version}`,
    label: `v${version.version} · ${version.status === 'PUBLISHED' ? '已发布' : version.status === 'DRAFT' ? '草稿' : '历史版本'}`,
  }))

  return (
    <>
      <div className="team-configuration-editor">
        {actionError && <Alert className="team-config-action-error" type="error" showIcon closable message="团队配置操作失败" description={actionError} onClose={() => setActionError(null)} />}
        <header className="team-config-heading">
          <div className="team-config-heading-main">
            <Title level={3}>{team.name}</Title>
            <div className="team-config-heading-meta">
              <Tag color={team.status === 'DRAFT' ? 'gold' : team.status === 'PUBLISHED' ? 'green' : 'default'}>{versionPresentationStatus}</Tag>
              <Text type="secondary">TeamVersion v{team.version} · {activeMembers.length} 名成员</Text>
            </div>
          </div>
          <div className="team-config-header-actions">
            <label className="team-config-version-label">查看版本<Select aria-label="团队版本" value={`${team.team_id}:${team.version}`} onChange={(value) => {
              const version = teamVersions.find((item) => `${item.team_id}:${item.version}` === value)
              if (version) onSelectVersion(version)
            }} options={versionOptions} />
            </label>
            <Button type="link" onClick={() => setRuntimeHelpOpen(true)}>配置来源说明</Button>
            {team.status === 'PUBLISHED' && canManage && <Button onClick={() => void createNextDraft()} loading={busy}>从此版本创建草稿</Button>}
          </div>
        </header>

        <div className={`team-config-version-notice ${editable ? 'draft' : ''}`} role="status">
          <strong>{editable ? `正在编辑草稿 v${team.version}` : `${versionPresentationStatus} · v${team.version}`}</strong>
          <span>{editable ? '成员添加或移除会立即写入此草稿；策略字段保存前可以重置。' : '新团队对话使用已发布版本；已有对话保持创建时的版本配置。'}</span>
        </div>

        <div className="team-config-tabs" role="tablist" aria-label="团队配置分区">
          <button type="button" role="tab" id="team-tab-members" tabIndex={activeSection === 'members' ? 0 : -1} aria-selected={activeSection === 'members'} aria-controls="team-panel-members" onKeyDown={handleTabNavigation} onClick={() => setActiveSection('members')}>成员与运行环境 <span>{activeMembers.length}</span></button>
          <button type="button" role="tab" id="team-tab-policy" tabIndex={activeSection === 'policy' ? 0 : -1} aria-selected={activeSection === 'policy'} aria-controls="team-panel-policy" onKeyDown={handleTabNavigation} onClick={() => setActiveSection('policy')}>团队策略</button>
          <button type="button" role="tab" id="team-tab-versions" tabIndex={activeSection === 'versions' ? 0 : -1} aria-selected={activeSection === 'versions'} aria-controls="team-panel-versions" onKeyDown={handleTabNavigation} onClick={() => setActiveSection('versions')}>版本历史 <span>{teamVersions.length}</span></button>
        </div>

        <div className="team-config-content">
          {activeSection === 'members' && <section className="team-config-tab-panel" role="tabpanel" id="team-panel-members" aria-labelledby="team-tab-members">
            <div className="team-config-section-heading">
              <div><Title level={4}>成员与执行环境</Title><Text type="secondary">Harness、默认模型和配置来源固定在当前 TeamVersion。</Text></div>
              {editable && <Button type="primary" onClick={() => setAddMemberOpen(true)}>添加成员</Button>}
            </div>
            <div className="team-config-member-table-wrap">
              <table className="team-config-member-table">
                <thead><tr><th scope="col">团队成员</th><th scope="col">角色</th><th scope="col">执行 Harness</th><th scope="col">默认模型</th><th scope="col">并发 / 能力</th><th scope="col">状态</th><th scope="col">配置来源</th>{editable && <th scope="col">操作</th>}</tr></thead>
                <tbody>
                  {activeMembers.map((member) => {
                    const employee = employeeById.get(member.employee_id)
                    const provider = providersQuery.data?.items.find((item) => item.engine_name === member.engine_name)
                    const modelRoute = routesQuery.data?.items.find((item) => item.route_id === member.model_route_id)
                    const modelLabel = modelRoute?.profile.model_name ?? (member.model_route_id ? '路由不可用' : '未绑定模型路由')
                    return <tr key={member.member_id}>
                      <td><strong>{employee?.name ?? member.employee_id}</strong><small>员工 v{member.employee_version} · Deployment {member.deployment_id}</small></td>
                      <td><Tag color={member.role === 'ROUTER' ? 'blue' : member.role === 'FINALIZER' ? 'purple' : 'default'}>{member.role}</Tag><small>{member.role === 'ROUTER' ? '拆分任务' : member.role === 'FINALIZER' ? '汇总交付' : '执行成员'}</small></td>
                      <td><strong>{provider?.display_name ?? member.engine_name}</strong><small>{member.engine_name} · TeamVersion 固定配置</small></td>
                      <td><strong className={!modelRoute ? 'team-config-missing-value' : undefined}>{modelLabel}</strong><small>{modelRoute ? `${modelRoute.alias} · ${modelRoute.profile.provider} · TeamVersion 固定引用` : '请检查 Deployment 覆盖或有效默认路由'}</small></td>
                      <td><strong>并发 {member.max_concurrency}</strong><small>{member.capabilities.length ? member.capabilities.join('、') : '未登记能力'}</small></td>
                      <td><Tag color={member.status === 'ACTIVE' ? 'green' : 'default'}>{member.status === 'ACTIVE' ? '可用' : member.status}</Tag></td>
                      <td><Space direction="vertical" size={2}><Link to="/enterprise/deployments">引擎来源</Link><Link to="/enterprise/models">模型路由</Link></Space></td>
                      {editable && <td><Button danger type="link" onClick={() => void removeMember(member)} loading={busy}>移除</Button></td>}
                    </tr>
                  })}
                  {!activeMembers.length && <tr><td colSpan={editable ? 8 : 7}><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前草稿还没有成员" /></td></tr>}
                </tbody>
              </table>
            </div>
            <p className="team-config-member-note">成员添加或移除会立即写入当前草稿。密钥不会在此页面显示。</p>
            {!activeMembers.every((member) => member.model_route_id && routesQuery.data?.items.some((route) => route.route_id === member.model_route_id)) && activeMembers.length > 0 && <Alert type="warning" showIcon message="有成员未绑定可用模型路由" description="请检查对应 Deployment 的 ModelRoute 覆盖或当前有效默认路由。" />}
          </section>}

          {activeSection === 'policy' && <section className="team-config-tab-panel" role="tabpanel" id="team-panel-policy" aria-labelledby="team-tab-policy">
            <div className="team-config-section-heading"><div><Title level={4}>团队策略</Title><Text type="secondary">这些规则决定团队如何规划任务、等待确认和交付产物。</Text></div></div>
            <div className="team-config-policy-grid">
              <label className="team-config-field">编排模式<Select aria-label="编排模式" value={orchestrationMode} disabled={!editable} onChange={setOrchestrationMode} options={[{ value: 'HYBRID', label: 'HYBRID · Router 规划 + 用户确认' }, { value: 'ROUTER', label: 'ROUTER · 自动执行' }, { value: 'USER', label: 'USER · 手动分配' }]} /></label>
              <label className="team-config-field">计划审批<Select aria-label="计划审批" value={approvalMode} disabled={!editable} onChange={setApprovalMode} options={[{ value: 'CONFIRM', label: 'CONFIRM · 用户确认计划后执行' }, { value: 'AUTO', label: 'AUTO · 校验后自动执行' }, { value: 'MANUAL', label: 'MANUAL · 手动调度' }]} /></label>
              <label className="team-config-field">最大并发任务<InputNumber aria-label="最大并发任务" min={1} max={100} value={maxConcurrency} disabled={!editable} onChange={(value) => setMaxConcurrency(Math.max(1, Number(value ?? 1)))} /></label>
              <label className="team-config-field">产物交付<Select aria-label="产物交付" value={deliveryPolicy} disabled={!editable} onChange={setDeliveryPolicy} options={[{ value: 'CONFIRM', label: 'CONFIRM · 用户确认后交付' }, { value: 'ATTACHMENTS', label: 'ATTACHMENTS · 自动附带' }, { value: 'MANUAL', label: 'MANUAL · 手动选择' }]} /></label>
              <label className="team-config-field">Router Agent<Select aria-label="Router Agent" value={routerMemberId || undefined} disabled={!editable} onChange={setRouterMemberId} options={activeMemberOptions} placeholder="选择 Router Agent" /></label>
              <label className="team-config-field">Finalizer Agent<Select aria-label="Finalizer Agent" value={finalizerMemberId || undefined} disabled={!editable} onChange={setFinalizerMemberId} options={activeMemberOptions} placeholder="选择 Finalizer Agent" /></label>
            </div>
            <p className="team-config-member-note">策略字段仅保留在本地直到点击“保存策略更改”或“校验并发布”。重置操作只恢复本次加载的策略值，不会撤销已立即写入草稿的成员增删。</p>
          </section>}

          {activeSection === 'versions' && <section className="team-config-tab-panel" role="tabpanel" id="team-panel-versions" aria-labelledby="team-tab-versions">
            <div className="team-config-section-heading"><div><Title level={4}>版本历史</Title><Text type="secondary">已创建的 Conversation 保持其绑定版本；切换查看不会修改版本。</Text></div></div>
            <div className="team-config-version-list">
              {teamVersions.map((version) => (
                <button className={versionKey(version) === versionKey(team) ? 'team-config-version-row current' : 'team-config-version-row'} key={versionKey(version)} type="button" onClick={() => onSelectVersion(version)} aria-current={versionKey(version) === versionKey(team) ? 'true' : undefined}>
                  <span><strong>v{version.version}</strong><small>{version.version === team.version ? '当前查看' : `${version.members?.length ?? 0} 名成员`}</small></span>
                  <Tag color={version.status === 'PUBLISHED' ? 'green' : version.status === 'DRAFT' ? 'gold' : 'default'}>{versionStatusLabel(version.status)}</Tag>
                  <span className="team-config-version-meta">{version.orchestration_mode ?? 'HYBRID'} · 并发 {version.max_concurrency ?? 1}</span>
                </button>
              ))}
            </div>
          </section>}
        </div>

        <footer className="team-config-actions">
          <div className="team-config-action-hint">
            {editable ? <><strong>{policyDirty ? '有未保存的策略更改' : `草稿 v${team.version}`}</strong><span>成员添加或移除会立即写入草稿。</span></> : <><strong>{canManage ? versionPresentationStatus : '当前身份只读'}</strong><span>{canManage ? '创建新草稿后才能修改团队配置。' : '仅具备团队管理权限的成员可以编辑或发布。'}</span></>}
          </div>
          <Space wrap>
            {editable && policyDirty && <Button onClick={resetPolicyChanges}>重置未保存策略改动</Button>}
            {editable && <Button loading={busy} disabled={!policyDirty} onClick={() => void savePolicy()}>保存策略更改</Button>}
            {editable && <Button type="primary" loading={busy} disabled={!routerMemberId || !finalizerMemberId || routerMemberId === finalizerMemberId} onClick={() => void publish()}>校验并发布 TeamVersion</Button>}
          </Space>
        </footer>
      </div>

      <Modal title="Harness 引擎与默认模型在哪里配置" open={runtimeHelpOpen} onCancel={() => setRuntimeHelpOpen(false)} footer={<Button type="primary" onClick={() => setRuntimeHelpOpen(false)}>知道了</Button>} destroyOnHidden>
        <Space direction="vertical" size={12}>
          <Paragraph><Text strong>Harness / EngineProvider：</Text>到<Link to="/enterprise/deployments">部署记录</Link>选择员工 Deployment，在运行配置里设置 ExecutionProfile。</Paragraph>
          <Paragraph><Text strong>默认模型：</Text>Deployment 的 ModelRoute 覆盖优先；未覆盖时使用 Conversation 创建身份解析的有效默认路由。到<Link to="/enterprise/models">模型管理</Link>查看或维护 ModelRoute。</Paragraph>
          <Alert type="info" showIcon message="修改来源后，草稿需移除并重新添加成员，再发布新 TeamVersion。已发布版本和已有 Conversation 保持原配置。" />
        </Space>
      </Modal>
      <Modal
        title="添加员工部署"
        open={addMemberOpen}
        onCancel={() => setAddMemberOpen(false)}
        onOk={() => void addMember()}
        okText="添加到团队草稿"
        cancelText="返回"
        confirmLoading={busy}
        okButtonProps={{ disabled: !selectedDeployment || !executionProfile || !selectedEngine }}
        destroyOnHidden
      >
        <div className="team-config-add-member-form">
          {deploymentsQuery.isError ? <Alert type="error" message="Deployment 列表读取失败" action={<Button onClick={() => void deploymentsQuery.refetch()}>重试</Button>} /> : !deployments.length ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有可添加的 ACTIVE Deployment。请先到部署记录配置员工。" /> : <Row gutter={[12, 12]}>
            <Col span={24}><label className="team-config-field">ACTIVE Deployment<Select aria-label="ACTIVE Deployment" value={selectedDeployment?.id} onChange={(value) => setSelectedDeploymentId(value)} options={deployments.map((deployment) => ({ value: deployment.id, label: `${employeeById.get(deployment.employee_id)?.name ?? deployment.employee_id} · v${deployment.version}` }))} placeholder="选择员工 Deployment" /></label></Col>
            <Col xs={24} md={10}><label className="team-config-field">团队角色<Select aria-label="新成员团队角色" value={memberRole} onChange={setMemberRole} options={[{ value: 'MEMBER', label: 'MEMBER · 执行成员' }, { value: 'ROUTER', label: 'ROUTER · 任务拆分' }, { value: 'FINALIZER', label: 'FINALIZER · 结果汇总' }]} /></label></Col>
            <Col xs={24} md={6}><label className="team-config-field">成员并发<InputNumber aria-label="成员最大并发" min={1} max={100} value={memberConcurrency} onChange={(value) => setMemberConcurrency(Math.max(1, Number(value ?? 1)))} /></label></Col>
            <Col xs={24} md={8}><div className="team-config-runtime-summary"><Text type="secondary">解析出的执行环境</Text><strong>{executionProfile ? providerForSelection?.display_name ?? executionProfile.engine_name : '未就绪'}</strong><Text>{selectedModelRoute?.profile.model_name ?? '未绑定模型路由'}</Text></div></Col>
            <Col span={24}><div className="team-config-capabilities"><Text strong>可用能力</Text>{selectedEngineCapabilities.length ? <Checkbox.Group value={memberCapabilities} onChange={(values) => setMemberCapabilities(values as string[])} options={selectedEngineCapabilities.map((capability) => ({ value: capability, label: capability }))} /> : <Text type="secondary">当前引擎尚未声明可选能力。</Text>}</div></Col>
            <Col span={24}><Alert type={executionProfile && selectedEngine ? 'info' : 'warning'} showIcon message={executionProfile && selectedEngine ? `Harness：${providerForSelection?.display_name ?? executionProfile.engine_name} · 默认模型：${selectedModelRoute?.profile.model_name ?? '未绑定'}` : '该 Deployment 没有可用的已发布 EngineProvider，请先到部署记录配置运行环境。'} description={`模型来源：${routeSource}。引擎和路由将保存为成员快照；添加后会立即写入草稿。`} /></Col>
          </Row>}
        </div>
      </Modal>
    </>
  )
}
