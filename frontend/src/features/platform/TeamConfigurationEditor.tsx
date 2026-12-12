import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Checkbox, Col, Empty, InputNumber, Modal, Row, Select, Space, Spin, Tag, Typography, message } from 'antd'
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
  fakeUser: string
  canManage: boolean
  onChanged: () => Promise<void>
  onSelectVersion: (team: TeamVersionSummary) => void
}

/** 团队草稿配置编辑器；运行工作台与管理页共用同一配置入口。 */
export function TeamConfigurationEditor({ team, fakeUser, canManage, onChanged, onSelectVersion }: TeamConfigurationEditorProps) {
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
  const [busy, setBusy] = useState(false)
  const [runtimeHelpOpen, setRuntimeHelpOpen] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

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
  const employeeById = useMemo(() => new Map((employeesQuery.data?.items ?? []).map((employee) => [employee.id, employee])), [employeesQuery.data?.items])
  const activeMemberOptions = activeMembers.filter((member) => member.status === 'ACTIVE').map((member) => ({
    value: member.member_id,
    label: `${employeeById.get(member.employee_id)?.name ?? member.employee_id} · ${member.engine_name}`,
  }))
  const selectedEngineCapabilities = Object.entries(selectedEngine?.capabilities ?? {}).filter(([, enabled]) => enabled).map(([name]) => name)
  const isLoading = employeesQuery.isLoading || providersQuery.isLoading || routesQuery.isLoading || (editable && (deploymentsQuery.isLoading || profilesDefaultQuery.isLoading || routesDefaultQuery.isLoading || runtimeConfigQuery.isLoading || profileVersionsQuery.isLoading))
  const queryError = [employeesQuery.error, providersQuery.error, routesQuery.error, deploymentsQuery.error, profilesDefaultQuery.error, routesDefaultQuery.error, runtimeConfigQuery.error, profileVersionsQuery.error].find(Boolean)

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
  if (queryError) return <Alert type="error" showIcon message="团队配置读取失败" description={queryError instanceof Error ? queryError.message : '请稍后重试。'} action={<Button onClick={() => { void queryClient.invalidateQueries({ queryKey: ['team-management'] }) }}>重试</Button>} />

  return (
    <>
    <div className="team-configuration-editor">
      {actionError && <Alert type="error" showIcon closable message="团队配置操作失败" description={actionError} onClose={() => setActionError(null)} />}
      <div className="team-config-heading">
        <div>
          <Title level={3}>{team.name}</Title>
          <Text type="secondary">Team Version v{team.version} · {team.status === 'DRAFT' ? '草稿可编辑' : '已发布只读'} · {activeMembers.length} 名成员</Text>
        </div>
        <Space wrap>
          <Button type="link" onClick={() => setRuntimeHelpOpen(true)}>这些配置在哪里改？</Button>
          {team.status === 'PUBLISHED' && canManage && <Button loading={busy} onClick={() => void createNextDraft()}>从此版本创建草稿</Button>}
        </Space>
      </div>
      <Alert
        type={team.status === 'DRAFT' ? 'info' : 'success'}
        showIcon
        message={team.status === 'DRAFT' ? '草稿配置' : `已发布版本 v${team.version}`}
        description="已发布版本不可原地修改；新 Conversation 使用新版本，已创建的 Conversation 保持原配置。"
      />
      <Card title="团队策略" size="small">
        <Row gutter={[16, 12]}>
          <Col xs={24} md={12}><label className="team-config-field">编排模式<Select aria-label="编排模式" value={orchestrationMode} disabled={!editable} onChange={setOrchestrationMode} options={[{ value: 'HYBRID', label: 'HYBRID · Router 规划 + 用户确认' }, { value: 'ROUTER', label: 'ROUTER · 自动执行' }, { value: 'USER', label: 'USER · 手动分配' }]} /></label></Col>
          <Col xs={24} md={12}><label className="team-config-field">计划审批<Select aria-label="计划审批" value={approvalMode} disabled={!editable} onChange={setApprovalMode} options={[{ value: 'CONFIRM', label: 'CONFIRM · 用户确认计划后执行' }, { value: 'AUTO', label: 'AUTO · 校验后自动执行' }, { value: 'MANUAL', label: 'MANUAL · 手动调度' }]} /></label></Col>
          <Col xs={24} md={12}><label className="team-config-field">最大并发任务<InputNumber aria-label="最大并发任务" min={1} max={100} value={maxConcurrency} disabled={!editable} onChange={(value) => setMaxConcurrency(Math.max(1, Number(value ?? 1)))} /></label></Col>
          <Col xs={24} md={12}><label className="team-config-field">产物交付<Select aria-label="产物交付" value={deliveryPolicy} disabled={!editable} onChange={setDeliveryPolicy} options={[{ value: 'CONFIRM', label: 'CONFIRM · 用户确认后交付' }, { value: 'ATTACHMENTS', label: 'ATTACHMENTS · 自动附带' }, { value: 'MANUAL', label: 'MANUAL · 手动选择' }]} /></label></Col>
          <Col xs={24} md={12}><label className="team-config-field">Router Agent<Select aria-label="Router Agent" value={routerMemberId || undefined} disabled={!editable} onChange={setRouterMemberId} options={activeMemberOptions} placeholder="选择 Router Agent" /></label></Col>
          <Col xs={24} md={12}><label className="team-config-field">Finalizer Agent<Select aria-label="Finalizer Agent" value={finalizerMemberId || undefined} disabled={!editable} onChange={setFinalizerMemberId} options={activeMemberOptions} placeholder="选择 Finalizer Agent" /></label></Col>
        </Row>
      </Card>
      <Card title="团队成员与运行配置" size="small" extra={editable ? <Tag color="blue">草稿版本</Tag> : <Tag>只读快照</Tag>}>
        <div className="team-config-members">
          {activeMembers.map((member) => {
            const employee = employeeById.get(member.employee_id)
            const provider = providersQuery.data?.items.find((item) => item.engine_name === member.engine_name)
            const modelRoute = routesQuery.data?.items.find((item) => item.route_id === member.model_route_id)
            const sourceLabel = member.model_route_id
              ? (modelRoute ? `ModelRoute · ${modelRoute.alias}` : 'ModelRoute 当前不可用')
              : '未绑定 ModelRoute'
            return <article className="team-config-member" key={member.member_id}>
              <div className="team-config-member-head">
                <div className="team-config-avatar">{(employee?.name ?? member.employee_id).slice(0, 1)}</div>
                <div className="team-config-member-name"><strong>{employee?.name ?? member.employee_id}</strong><Text type="secondary">员工 v{member.employee_version} · Deployment {member.deployment_id}</Text></div>
                <Tag color={member.status === 'ACTIVE' ? 'green' : 'default'}>{member.status === 'ACTIVE' ? '可用' : member.status}</Tag>
                <Tag>{member.role}</Tag>
              </div>
              <Row gutter={[12, 12]} className="team-config-runtime-grid">
                <Col xs={24} lg={12}><div className="team-runtime-cell"><Text type="secondary">Harness / EngineProvider</Text><strong>{provider?.display_name ?? member.engine_name}</strong><Text code>{member.engine_name} · TeamVersion 固定配置</Text><Link to="/enterprise/deployments">在部署记录配置</Link></div></Col>
                <Col xs={24} lg={12}><div className="team-runtime-cell"><Text type="secondary">默认模型 / ModelRoute</Text><strong>{modelRoute?.profile.model_name ?? (member.model_route_id ? '路由不存在或不可用' : '未绑定模型路由')}</strong><Text>{modelRoute ? `${modelRoute.alias} · ${modelRoute.profile.provider} · TeamVersion 固定引用` : sourceLabel}</Text><Link to="/enterprise/models">在模型管理查看路由</Link></div></Col>
              </Row>
              <div className="team-config-member-foot"><Text type="secondary">成员并发 {member.max_concurrency} · 能力 {member.capabilities.length ? member.capabilities.join('、') : '未登记'}</Text>{editable && <Button danger type="link" onClick={() => void removeMember(member)}>移除此成员</Button>}</div>
              {!modelRoute && <Alert type="warning" showIcon message="此成员未绑定有效模型路由" description="请检查该 Deployment 的 ModelRoute 覆盖或有效默认路由。密钥不会在此页面显示。" />}
            </article>
          })}
          {!activeMembers.length && <Empty description="草稿团队还没有成员。请从已发布的员工 Deployment 添加成员。" />}
        </div>
        {editable && <div className="team-config-add-member">
          <Title level={5}>添加员工部署</Title>
          {deploymentsQuery.isError ? <Alert type="error" message="Deployment 列表读取失败" action={<Button onClick={() => void deploymentsQuery.refetch()}>重试</Button>} /> : <Row gutter={[12, 12]}>
            <Col xs={24} md={10}><label className="team-config-field">ACTIVE Deployment<Select aria-label="ACTIVE Deployment" value={selectedDeployment?.id} onChange={(value) => setSelectedDeploymentId(value)} options={deployments.map((deployment) => ({ value: deployment.id, label: `${employeeById.get(deployment.employee_id)?.name ?? deployment.employee_id} · v${deployment.version}` }))} placeholder="选择员工 Deployment" /></label></Col>
            <Col xs={24} md={6}><label className="team-config-field">团队角色<Select aria-label="新成员团队角色" value={memberRole} onChange={setMemberRole} options={[{ value: 'MEMBER', label: 'MEMBER · 执行成员' }, { value: 'ROUTER', label: 'ROUTER · 任务拆分' }, { value: 'FINALIZER', label: 'FINALIZER · 结果汇总' }]} /></label></Col>
            <Col xs={24} md={4}><label className="team-config-field">成员并发<InputNumber aria-label="成员最大并发" min={1} max={100} value={memberConcurrency} onChange={(value) => setMemberConcurrency(Math.max(1, Number(value ?? 1)))} /></label></Col>
            <Col xs={24} md={4}><div className="team-config-runtime-summary"><Text type="secondary">解析执行环境</Text><strong>{executionProfile ? providerForSelection?.display_name ?? executionProfile.engine_name : '未就绪'}</strong><Text>{selectedModelRoute?.profile.model_name ?? '未绑定模型路由'}</Text></div></Col>
            <Col span={24}><div className="team-config-capabilities"><Text strong>可用能力快照</Text>{selectedEngineCapabilities.length ? <Checkbox.Group value={memberCapabilities} onChange={(values) => setMemberCapabilities(values as string[])} options={selectedEngineCapabilities.map((capability) => ({ value: capability, label: capability }))} /> : <Text type="secondary">当前引擎尚未声明可选能力。</Text>}</div></Col>
            <Col span={24}><Alert type={executionProfile && selectedEngine ? 'info' : 'warning'} showIcon message={executionProfile && selectedEngine ? `Harness：${providerForSelection?.display_name ?? executionProfile.engine_name} · 默认模型：${selectedModelRoute?.profile.model_name ?? '未绑定'}` : '该 Deployment 没有可用的已发布 EngineProvider，请先到部署记录配置运行环境。'} description={`模型来源：${routeSource}。引擎和路由会作为成员快照写入此 TeamVersion。`} /></Col>
            <Col span={24}><Button type="primary" loading={busy} disabled={!selectedDeployment || !executionProfile || !selectedEngine} onClick={() => void addMember()}>添加到团队草稿</Button></Col>
          </Row>}
        </div>}
      </Card>
      <Space wrap>
        {editable && <Button loading={busy} onClick={() => void savePolicy()}>保存团队配置</Button>}
        {editable && <Button type="primary" loading={busy} disabled={!routerMemberId || !finalizerMemberId || routerMemberId === finalizerMemberId} onClick={() => void publish()}>校验并发布 TeamVersion</Button>}
      </Space>
    </div>
    <Modal title="Harness 引擎与默认模型在哪里配置" open={runtimeHelpOpen} onCancel={() => setRuntimeHelpOpen(false)} footer={<Button type="primary" onClick={() => setRuntimeHelpOpen(false)}>知道了</Button>} destroyOnHidden>
      <Space direction="vertical" size={12}>
        <Paragraph><Text strong>Harness / EngineProvider：</Text>到<Link to="/enterprise/deployments">部署记录</Link>选择员工 Deployment，在运行配置里设置 ExecutionProfile。</Paragraph>
        <Paragraph><Text strong>默认模型：</Text>Deployment 的 ModelRoute 覆盖优先；未覆盖时使用 Conversation 创建身份解析的有效默认路由。到<Link to="/enterprise/models">模型管理</Link>查看或维护 ModelRoute。</Paragraph>
        <Alert type="info" showIcon message="修改来源后，草稿需移除并重新添加成员，再发布新 TeamVersion。已发布版本和已有 Conversation 保持原配置。" />
      </Space>
    </Modal>
    </>
  )
}
