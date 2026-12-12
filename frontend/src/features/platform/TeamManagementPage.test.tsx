import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'

import { TeamManagementPage } from './TeamManagementPage'

const { api, identity } = vi.hoisted(() => ({
  api: {
    listTeams: vi.fn(),
    getTeam: vi.fn(),
    createTeam: vi.fn(),
    forkTeamRevision: vi.fn(),
    updateTeamPolicy: vi.fn(),
    updateTeamRoles: vi.fn(),
    addTeamMember: vi.fn(),
    removeTeamMember: vi.fn(),
    publishTeam: vi.fn(),
    getDeploymentRuntimeConfig: vi.fn(),
    getEffectiveEngineProfileDefault: vi.fn(),
    getEffectiveModelRouteDefault: vi.fn(),
    listDeployments: vi.fn(),
    listDigitalEmployees: vi.fn(),
    listEngineProviders: vi.fn(),
    listExecutionProfileVersions: vi.fn(),
    listModelRoutes: vi.fn(),
  },
  identity: { fakeUser: 'admin-local', roleName: '管理员' },
}))

vi.mock('../../api/client', () => api)
vi.mock('../management/TenantContext', () => ({
  useTenantContext: () => ({ fakeUser: identity.fakeUser, currentIdentity: { roleName: identity.roleName, tenantName: '租户 A' } }),
}))

const member = {
  member_id: 'member-1', employee_id: 'employee-1', employee_version: 3, deployment_id: 'deployment-1',
  role: 'MEMBER' as const, engine_name: 'deepseek_harness', model_route_id: 'route-1',
  capabilities: ['tool_calls'], max_concurrency: 2, status: 'ACTIVE',
}
const publishedTeam = {
  team_id: 'team-1', version: 2, name: '数据分析团队', status: 'PUBLISHED',
  orchestration_mode: 'HYBRID', approval_mode: 'CONFIRM', max_concurrency: 3,
  delivery_policy: 'CONFIRM' as const, router_member_id: 'member-router', finalizer_member_id: 'member-finalizer', members: [member],
}
const draftTeam = { ...publishedTeam, version: 3, status: 'DRAFT', router_member_id: null, finalizer_member_id: null, members: [] }

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return {
    queryClient,
    ...render(<QueryClientProvider client={queryClient}><MemoryRouter><TeamManagementPage /></MemoryRouter></QueryClientProvider>),
  }
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  identity.fakeUser = 'admin-local'
  identity.roleName = '管理员'
  api.listTeams.mockResolvedValue({ items: [publishedTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(publishedTeam)
  api.listDigitalEmployees.mockResolvedValue({ items: [{ id: 'employee-1', name: '销售数据准备', status: 'ACTIVE' }] })
  api.listEngineProviders.mockResolvedValue({ items: [{ engine_name: 'deepseek_harness', display_name: 'DeepSeek Harness', supported_model_protocols: ['openai-chat-completions'], capabilities: { tool_calls: true }, execution_mode: 'NATIVE' }] })
  api.listModelRoutes.mockResolvedValue({ items: [{ route_id: 'route-1', alias: 'sales-analytics', status: 'ACTIVE', profile: { model_name: 'deepseek-v4-flash', provider: 'DeepSeek', endpoint: 'https://example.invalid/v1' } }] })
  api.listDeployments.mockResolvedValue({ items: [{ id: 'deployment-1', employee_id: 'employee-1', version: 3, status: 'ACTIVE' }] })
  api.getDeploymentRuntimeConfig.mockResolvedValue({ revision: { mode: 'INHERIT', execution_profile_id: null, execution_profile_version: null, model_route_id: null } })
  api.getEffectiveEngineProfileDefault.mockResolvedValue({ profile: { profile_id: 'profile-1', version: 1, engine_name: 'deepseek_harness', status: 'PUBLISHED' }, source: 'TENANT_DEFAULT' })
  api.getEffectiveModelRouteDefault.mockResolvedValue({ route: { route_id: 'route-1', alias: 'sales-analytics', profile: { model_name: 'deepseek-v4-flash', provider: 'DeepSeek' } }, source: 'TENANT_DEFAULT' })
  api.listExecutionProfileVersions.mockResolvedValue({ items: [{ id: 'profile-1', version: 1, engine_name: 'deepseek_harness', model_alias: null, status: 'PUBLISHED' }] })
  api.updateTeamPolicy.mockResolvedValue(publishedTeam)
  api.updateTeamRoles.mockResolvedValue(publishedTeam)
  api.removeTeamMember.mockResolvedValue(publishedTeam)
  api.publishTeam.mockResolvedValue({ ...publishedTeam, status: 'PUBLISHED', version: 3 })
})

test('administrator sees team version, Harness, model route and draft controls', async () => {
  const user = userEvent.setup()
  renderPage()

  expect(await screen.findByRole('heading', { name: '团队管理' })).toBeInTheDocument()
  expect(await screen.findByText('数据分析团队')).toBeInTheDocument()
  expect(await screen.findByText('DeepSeek Harness')).toBeInTheDocument()
  expect(await screen.findByText(/TeamVersion 固定引用/)).toBeInTheDocument()
  expect(screen.getByText('deepseek-v4-flash')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '新建团队' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '从此版本创建草稿' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '引擎来源' })).toHaveAttribute('href', '/enterprise/deployments')
  expect(screen.getByRole('link', { name: '模型路由' })).toHaveAttribute('href', '/enterprise/models')
  await user.click(screen.getByRole('tab', { name: /团队策略/ }))
  expect(screen.getByRole('combobox', { name: '编排模式' })).toBeDisabled()
})

test('groups versions by team and switches to the exact version from the detail header', async () => {
  const user = userEvent.setup()
  const publishedV2 = { ...publishedTeam, version: 2 }
  const draftV3 = { ...draftTeam, version: 3 }
  const otherTeam = { ...publishedTeam, team_id: 'team-2', name: '运营支持团队', version: 1 }
  api.listTeams.mockResolvedValue({ items: [publishedV2, draftV3, otherTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockImplementation(async (teamId: string, version: number) => {
    if (teamId === 'team-1' && version === 3) return { ...draftV3, name: '数据分析团队' }
    if (teamId === 'team-1' && version === 2) return publishedV2
    return otherTeam
  })
  renderPage()

  const directory = await screen.findByRole('navigation', { name: '租户团队目录' })
  await waitFor(() => expect(directory.querySelectorAll('.team-management-item')).toHaveLength(2))
  expect(within(directory).getByRole('button', { name: /数据分析团队/ })).toHaveTextContent('2 个版本')
  expect(await screen.findByRole('heading', { name: '数据分析团队' })).toBeInTheDocument()
  expect(await screen.findByRole('combobox', { name: '团队版本' })).toBeInTheDocument()

  await user.click(screen.getByRole('combobox', { name: '团队版本' }))
  await user.click(await screen.findByText('v2 · 已发布'))
  await waitFor(() => expect(api.getTeam).toHaveBeenCalledWith('team-1', 2, 'admin-local'))
  expect(await screen.findByText('已发布只读 · v2')).toBeInTheDocument()

  await user.click(within(directory).getByRole('button', { name: /运营支持团队/ }))
  await waitFor(() => expect(api.getTeam).toHaveBeenCalledWith('team-2', 1, 'admin-local'))
  expect(await screen.findByRole('heading', { name: '运营支持团队' })).toBeInTheDocument()
})

test('separates policy and version history and resets only unsaved policy fields', async () => {
  const user = userEvent.setup()
  const configuredDraft = { ...draftTeam, version: 3 }
  api.listTeams.mockResolvedValue({ items: [{ ...publishedTeam, version: 2 }, configuredDraft], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockImplementation(async (_teamId: string, version: number) => version === 2 ? { ...publishedTeam, version: 2 } : configuredDraft)
  renderPage()

  await screen.findByRole('heading', { name: '数据分析团队' })
  await user.click(screen.getByRole('tab', { name: '团队策略' }))
  const orchestration = screen.getByRole('combobox', { name: '编排模式' })
  await user.click(orchestration)
  await user.click(await screen.findByText('ROUTER · 自动执行'))
  expect(screen.getByRole('button', { name: '重置未保存策略改动' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '保存策略更改' })).toBeEnabled()
  await user.click(screen.getByRole('button', { name: '重置未保存策略改动' }))
  expect(screen.queryByRole('button', { name: '重置未保存策略改动' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: '保存策略更改' })).toBeDisabled()
  expect(screen.getByText('HYBRID · Router 规划 + 用户确认', { selector: '.ant-select-selection-item' })).toBeInTheDocument()

  await user.click(screen.getByRole('tab', { name: /版本历史/ }))
  const publishedVersion = await screen.findByRole('button', { name: /v2/ })
  await user.click(publishedVersion)
  await waitFor(() => expect(api.getTeam).toHaveBeenCalledWith('team-1', 2, 'admin-local'))
  expect(await screen.findByText('已发布只读 · v2')).toBeInTheDocument()
}, 15000)

test('configuration tabs support arrow-key navigation and keep one selected tab', async () => {
  api.listTeams.mockResolvedValue({ items: [publishedTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(publishedTeam)
  renderPage()
  await screen.findByRole('heading', { name: '数据分析团队' })

  const membersTab = screen.getByRole('tab', { name: /成员与运行环境/ })
  const policyTab = screen.getByRole('tab', { name: '团队策略' })
  membersTab.focus()
  fireEvent.keyDown(membersTab, { key: 'ArrowRight' })

  expect(policyTab).toHaveAttribute('aria-selected', 'true')
  expect(policyTab).toHaveFocus()
  expect(membersTab).toHaveAttribute('tabindex', '-1')
})

test('read-only member can inspect runtime configuration but cannot create or fork teams', async () => {
  identity.fakeUser = 'member-local'
  identity.roleName = '成员'
  api.listTeams.mockResolvedValue({ items: [publishedTeam], permissions: { can_manage: false, can_operate: true } })
  renderPage()

  expect(await screen.findByText('DeepSeek Harness')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '新建团队' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '从此版本创建草稿' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: '校验并发布 TeamVersion' })).not.toBeInTheDocument()
})

test('changing tenant identity reloads only that tenant team directory', async () => {
  const otherTeam = { ...publishedTeam, team_id: 'team-b', name: '租户 B 的客户支持团队' }
  api.listTeams.mockImplementation(async (fakeUser: string) => ({
    items: fakeUser === 'admin-other' ? [otherTeam] : [publishedTeam],
    permissions: { can_manage: true, can_operate: true },
  }))
  api.getTeam.mockImplementation(async (teamId: string) => teamId === 'team-b' ? otherTeam : publishedTeam)
  const view = renderPage()

  expect(await screen.findByRole('heading', { name: '数据分析团队' })).toBeInTheDocument()
  identity.fakeUser = 'admin-other'
  view.rerender(<QueryClientProvider client={view.queryClient}><MemoryRouter><TeamManagementPage /></MemoryRouter></QueryClientProvider>)

  expect(await screen.findByRole('heading', { name: '租户 B 的客户支持团队' })).toBeInTheDocument()
  expect(api.listTeams).toHaveBeenCalledWith('admin-other')
  expect(screen.queryByRole('button', { name: /数据分析团队/ })).not.toBeInTheDocument()
})

test('team list and selected version errors keep context and offer retry', async () => {
  const user = userEvent.setup()
  api.listTeams.mockRejectedValueOnce(new Error('temporary list timeout')).mockResolvedValue({ items: [publishedTeam], permissions: { can_manage: true, can_operate: true } })
  const listView = renderPage()

  expect(await screen.findByRole('alert')).toHaveTextContent('团队列表读取失败')
  await user.click(screen.getByRole('button', { name: '重试读取团队列表' }))
  expect(await screen.findByRole('navigation', { name: '租户团队目录' })).toBeInTheDocument()
  listView.unmount()

  api.listTeams.mockResolvedValue({ items: [publishedTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockRejectedValueOnce(new Error('temporary detail timeout')).mockResolvedValue(publishedTeam)
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('团队版本读取失败')
  expect(screen.getByRole('button', { name: /数据分析团队/ })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '重试读取团队版本' }))
  expect(await screen.findByText('DeepSeek Harness')).toBeInTheDocument()
})

test('configuration location explains Deployment and ModelRoute sources', async () => {
  const user = userEvent.setup()
  renderPage()

  await user.click(await screen.findByRole('button', { name: '配置来源说明' }))
  const dialog = screen.getByRole('dialog', { name: 'Harness 引擎与默认模型在哪里配置' })
  expect(within(dialog).getByRole('link', { name: '部署记录' })).toHaveAttribute('href', '/enterprise/deployments')
  expect(within(dialog).getByRole('link', { name: '模型管理' })).toHaveAttribute('href', '/enterprise/models')
})

test('draft editor resolves Deployment override Harness and ModelRoute before adding a member', async () => {
  const user = userEvent.setup()
  let currentTeam = { ...draftTeam, members: [] as typeof member[], router_member_id: null as string | null, finalizer_member_id: null as string | null }
  api.listTeams.mockResolvedValue({ items: [draftTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockImplementation(async () => currentTeam)
  api.getDeploymentRuntimeConfig.mockResolvedValue({ revision: { mode: 'OVERRIDE', execution_profile_id: 'profile-1', execution_profile_version: 1, model_route_id: 'route-1' } })
  api.addTeamMember.mockImplementation(async (_teamId, _version, input) => {
    const added = { ...member, ...input, member_id: 'member-new' }
    currentTeam = { ...draftTeam, members: [added as typeof member], router_member_id: 'member-new' }
    return currentTeam
  })
  renderPage()

  await user.click(await screen.findByRole('button', { name: '添加成员' }))
  const addDialog = screen.getByRole('dialog', { name: '添加员工部署' })
  expect(within(addDialog).getByRole('combobox', { name: 'ACTIVE Deployment' })).toBeInTheDocument()
  expect(within(addDialog).getByRole('combobox', { name: '新成员团队角色' })).toBeInTheDocument()
  expect(within(addDialog).getByRole('spinbutton', { name: '成员最大并发' })).toBeInTheDocument()
  expect(within(addDialog).getByText('可用能力')).toBeInTheDocument()
  expect(await within(addDialog).findByText(/Harness：DeepSeek Harness · 默认模型：deepseek-v4-flash/)).toBeInTheDocument()
  expect(screen.getByText(/模型来源：Deployment 覆盖/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '添加到团队草稿' }))

  expect(api.addTeamMember).toHaveBeenCalledWith('team-1', 3, expect.objectContaining({
    deployment_id: 'deployment-1', engine_name: 'deepseek_harness', model_route_id: 'route-1', role: 'MEMBER',
  }), 'admin-local')
})

test('draft editor warns when a member has no resolvable ModelRoute', async () => {
  const noRouteMember = { ...member, model_route_id: null }
  const noRouteTeam = { ...publishedTeam, members: [noRouteMember] }
  api.listTeams.mockResolvedValue({ items: [noRouteTeam], permissions: { can_manage: false, can_operate: false } })
  api.getTeam.mockResolvedValue(noRouteTeam)
  api.listModelRoutes.mockResolvedValue({ items: [] })
  renderPage()

  expect(await screen.findByText('未绑定模型路由')).toBeInTheDocument()
  expect(screen.getByText('有成员未绑定可用模型路由')).toBeInTheDocument()
})

test('administrator creates a team draft from the team management entry', async () => {
  const user = userEvent.setup()
  const created = { ...draftTeam, team_id: 'team-new', name: '新建研发团队' }
  let teams: typeof draftTeam[] = []
  api.listTeams.mockImplementation(async () => ({ items: teams, permissions: { can_manage: true, can_operate: true } }))
  api.createTeam.mockImplementation(async (name: string) => {
    teams = [{ ...created, name }]
    return { team_id: created.team_id, version: created.version, name, status: 'DRAFT' }
  })
  api.getTeam.mockImplementation(async () => teams[0] ?? created)
  renderPage()

  await user.click(await screen.findByRole('button', { name: '新建团队' }))
  await user.type(screen.getByLabelText('团队名称'), '新建研发团队')
  await user.click(screen.getByRole('button', { name: '创建草稿' }))

  expect(api.createTeam).toHaveBeenCalledWith('新建研发团队', 'admin-local')
  expect(await screen.findByRole('heading', { name: '新建研发团队' })).toBeInTheDocument()
  expect(await screen.findByText('草稿可编辑')).toBeInTheDocument()
})

test('draft editor shows inherited effective ModelRoute when the Deployment is INHERIT', async () => {
  const user = userEvent.setup()
  api.listTeams.mockResolvedValue({ items: [draftTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(draftTeam)
  api.getDeploymentRuntimeConfig.mockResolvedValue({ revision: { mode: 'INHERIT', execution_profile_id: null, execution_profile_version: null, model_route_id: null } })
  renderPage()

  await screen.findByRole('heading', { name: '数据分析团队' })
  await waitFor(() => expect(screen.queryByText('正在读取团队与运行配置…')).not.toBeInTheDocument(), { timeout: 5000 })
  await user.click(await screen.findByRole('button', { name: '添加成员' }, { timeout: 5000 }))
  expect(await screen.findByText(/模型来源：TENANT_DEFAULT/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '添加到团队草稿' }))
  expect(api.addTeamMember).toHaveBeenCalledWith('team-1', 3, expect.objectContaining({ model_route_id: 'route-1' }), 'admin-local')
})

test('draft member removal is immediate and the team can publish without a no-op save', async () => {
  const user = userEvent.setup()
  const configuredDraft = {
    ...draftTeam,
    members: [
      { ...member, member_id: 'router-1', role: 'ROUTER' as const },
      { ...member, member_id: 'finalizer-1', employee_id: 'employee-2', role: 'FINALIZER' as const },
      { ...member, member_id: 'member-3', employee_id: 'employee-3', role: 'MEMBER' as const },
    ],
    router_member_id: 'router-1',
    finalizer_member_id: 'finalizer-1',
  }
  api.listTeams.mockResolvedValue({ items: [configuredDraft], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(configuredDraft)
  api.listDigitalEmployees.mockResolvedValue({ items: [
    { id: 'employee-1', name: '销售数据准备', status: 'ACTIVE' },
    { id: 'employee-2', name: '报告汇总', status: 'ACTIVE' },
  ] })
  api.removeTeamMember.mockResolvedValue(configuredDraft)
  api.updateTeamPolicy.mockResolvedValue(configuredDraft)
  api.updateTeamRoles.mockResolvedValue(configuredDraft)
  api.publishTeam.mockResolvedValue({ ...configuredDraft, status: 'PUBLISHED', version: 4 })
  renderPage()

  expect(await screen.findByText('销售数据准备')).toBeInTheDocument()
  const removeButtons = await screen.findAllByRole('button', { name: '移除' })
  expect(removeButtons).toHaveLength(3)
  await user.click(removeButtons[2])
  expect(api.removeTeamMember).toHaveBeenCalledWith('team-1', 3, 'member-3', 'admin-local')

  expect(screen.getByRole('button', { name: /保存策略更改/ })).toBeDisabled()
  await waitFor(() => expect(screen.getByRole('button', { name: /校验并发布 TeamVersion/ })).toBeEnabled())
  await user.click(screen.getByRole('button', { name: /校验并发布 TeamVersion/ }))
  expect(api.updateTeamPolicy).toHaveBeenCalledWith('team-1', 3, expect.objectContaining({ orchestration_mode: 'HYBRID', approval_mode: 'CONFIRM' }), 'admin-local')
  expect(api.publishTeam).toHaveBeenCalledWith('team-1', 3, 'admin-local')
}, 10000)

test('draft cannot publish until separate Router and Finalizer members are configured', async () => {
  api.listTeams.mockResolvedValue({ items: [draftTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(draftTeam)
  renderPage()

  await screen.findByRole('heading', { name: '数据分析团队' })
  await waitFor(() => expect(screen.queryByText('正在读取团队与运行配置…')).not.toBeInTheDocument())
  const publishButton = await screen.findByRole('button', { name: '校验并发布 TeamVersion' })
  expect(publishButton).toBeDisabled()
  expect(api.publishTeam).not.toHaveBeenCalled()
})

test('stale draft policy update keeps the configuration page and reports the conflict', async () => {
  const user = userEvent.setup()
  api.listTeams.mockResolvedValue({ items: [draftTeam], permissions: { can_manage: true, can_operate: true } })
  api.getTeam.mockResolvedValue(draftTeam)
  api.updateTeamPolicy.mockRejectedValue(new Error('TEAM_VERSION_CONFLICT · 草稿已被其他管理员更新'))
  renderPage()

  await screen.findByRole('heading', { name: '数据分析团队' })
  await waitFor(() => expect(screen.queryByText('正在读取团队与运行配置…')).not.toBeInTheDocument())
  await user.click(screen.getByRole('tab', { name: '团队策略' }))
  await user.click(screen.getByRole('combobox', { name: '计划审批' }))
  await user.click(await screen.findByText('AUTO · 校验后自动执行'))
  await user.click(await screen.findByRole('button', { name: '保存策略更改' }))
  expect(await screen.findByText('TEAM_VERSION_CONFLICT · 草稿已被其他管理员更新')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: '数据分析团队' })).toBeInTheDocument()
})
