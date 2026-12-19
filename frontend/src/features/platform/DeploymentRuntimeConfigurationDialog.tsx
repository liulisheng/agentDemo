import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Checkbox, Input, InputNumber, Modal, Radio, Select, Space, Spin, Tag, Typography, message } from 'antd'
import { useEffect, useMemo, useState } from 'react'

import {
  getDeploymentRuntimeConfig,
  getSandboxProviders,
  getWorkspaceProfileVersion,
  createDeploymentWorkspaceProfile,
  getEffectiveEngineProfileDefault,
  getEffectiveModelRouteDefault,
  getEffectiveRuntimeStrategyDefault,
  listEngineProviders,
  listExecutionProfileVersions,
  listExecutionProfiles,
  listSelectableModelRoutes,
  saveDeploymentRuntimeConfig,
} from '../../api/client'
import type { ExecutionIsolationPolicy, ExecutionProfileSummary, RuntimeOptions, SandboxProviderOption } from '../../api/client'
import { useTenantContext } from '../management/TenantContext'
import { RuntimeStrategyPanel } from './RuntimeStrategyPanel'

const { Text } = Typography

function profileKey(profile: ExecutionProfileSummary) {
  return `${profile.id}#${profile.version}`
}

function decodeProfileKey(value?: string) {
  if (!value) return { id: null, version: null }
  const index = value.lastIndexOf('#')
  return index < 0
    ? { id: null, version: null }
    : { id: value.slice(0, index), version: Number(value.slice(index + 1)) }
}

function sandboxProviderLabel(value: string) {
  if (value === 'DOCKER') return 'Docker'
  if (value === 'KUBERNETES') return 'Kubernetes'
  if (value === 'CUBESANDBOX') return 'CubeSandbox'
  return value
}

export interface DeploymentRuntimeConfigurationDialogProps {
  open: boolean
  deploymentId?: string
  employeeName?: string
  canEdit: boolean
  onClose: () => void
  onSaved: () => void
  onSavedAndCreate?: () => void
}

export function DeploymentRuntimeConfigurationDialog({
  open,
  deploymentId,
  employeeName,
  canEdit,
  onClose,
  onSaved,
  onSavedAndCreate,
}: DeploymentRuntimeConfigurationDialogProps) {
  const { fakeUser, currentIdentity } = useTenantContext()
  const queryClient = useQueryClient()
  const [mode, setMode] = useState<'INHERIT' | 'OVERRIDE'>('INHERIT')
  const [profileValue, setProfileValue] = useState<string>()
  const [routeValue, setRouteValue] = useState<string>()
  const [reasoningMode, setReasoningMode] = useState<RuntimeOptions['reasoning_mode'] | 'INHERIT'>('INHERIT')
  const [reasoningEffort, setReasoningEffort] = useState<RuntimeOptions['reasoning_effort'] | 'INHERIT'>('INHERIT')
  const [responseVerbosity, setResponseVerbosity] = useState<RuntimeOptions['response_verbosity'] | 'INHERIT'>('INHERIT')
  const [reasoningBudget, setReasoningBudget] = useState<number | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [workspaceEnabled, setWorkspaceEnabled] = useState(false)
  const [workspaceOperations, setWorkspaceOperations] = useState<string[]>(['read', 'create', 'edit'])
  const [workspaceExtensions, setWorkspaceExtensions] = useState('.txt, .md, .csv, .json')
  const [workspaceMaxFileBytes, setWorkspaceMaxFileBytes] = useState(10 * 1024 * 1024)
  const [workspaceMaxFiles, setWorkspaceMaxFiles] = useState(100)
  const [workspaceMaxTotalBytes, setWorkspaceMaxTotalBytes] = useState(100 * 1024 * 1024)
  const [workspaceRecoveryDays, setWorkspaceRecoveryDays] = useState(7)
  const [isolationOverride, setIsolationOverride] = useState(false)
  const [isolationMode, setIsolationMode] = useState<ExecutionIsolationPolicy['mode']>('SANDBOX_REQUIRED')
  const [reuseScope, setReuseScope] = useState<ExecutionIsolationPolicy['reuse_scope']>('PER_CONVERSATION')
  const [providerKind, setProviderKind] = useState<ExecutionIsolationPolicy['provider_kind']>('AUTO')
  const [runtimeClass, setRuntimeClass] = useState('default')
  const [trustedCapabilities, setTrustedCapabilities] = useState<string[]>(['workflow.status.read'])
  const [maxActiveUserSandboxes, setMaxActiveUserSandboxes] = useState(1)
  const [maxActiveTenantSandboxes, setMaxActiveTenantSandboxes] = useState(10)
  const [idleTtlSeconds, setIdleTtlSeconds] = useState(900)
  const [cpuLimitMillis, setCpuLimitMillis] = useState(1000)
  const [memoryLimitMb, setMemoryLimitMb] = useState(512)
  const [maxExecutionSeconds, setMaxExecutionSeconds] = useState(300)
  const [networkPolicy, setNetworkPolicy] = useState('default-deny')

  const configQuery = useQuery({
    queryKey: ['deployment-runtime-config', fakeUser, deploymentId],
    queryFn: () => getDeploymentRuntimeConfig(deploymentId!, fakeUser),
    enabled: open && Boolean(deploymentId),
  })
  const workspacePolicyQuery = useQuery({
    queryKey: ['workspace-profile-policy', fakeUser, configQuery.data?.revision?.workspace_profile_id, configQuery.data?.revision?.workspace_profile_version],
    queryFn: () => getWorkspaceProfileVersion(configQuery.data!.revision!.workspace_profile_id!, configQuery.data!.revision!.workspace_profile_version!, fakeUser),
    enabled: open && Boolean(configQuery.data?.revision?.workspace_profile_id && configQuery.data?.revision?.workspace_profile_version),
  })
  const profilesQuery = useQuery({
    queryKey: ['execution-profiles', fakeUser],
    queryFn: () => listExecutionProfiles(fakeUser),
    enabled: open,
  })
  const profileRows = profilesQuery.data?.items ?? []
  const profileVersionsQuery = useQuery({
    queryKey: ['execution-profile-versions', fakeUser, profileRows.map((item) => item.id).join(',')],
    queryFn: async () => Promise.all(profileRows.map((item) => listExecutionProfileVersions(item.id, fakeUser))),
    enabled: open && profileRows.length > 0,
  })
  const routesQuery = useQuery({
    queryKey: ['selectable-model-routes', fakeUser],
    queryFn: () => listSelectableModelRoutes(fakeUser),
    enabled: open,
  })
  const providersQuery = useQuery({
    queryKey: ['engine-providers', fakeUser],
    queryFn: () => listEngineProviders(fakeUser),
    enabled: open,
  })
  const sandboxProvidersQuery = useQuery({
    queryKey: ['sandbox-providers', fakeUser],
    queryFn: () => getSandboxProviders(fakeUser),
    enabled: open,
  })
  const effectiveEngineQuery = useQuery({
    queryKey: ['runtime-default-engine-effective', fakeUser],
    queryFn: () => getEffectiveEngineProfileDefault(fakeUser),
    enabled: open,
  })
  const effectiveRouteQuery = useQuery({
    queryKey: ['runtime-default-route-effective', fakeUser],
    queryFn: () => getEffectiveModelRouteDefault(fakeUser),
    enabled: open,
  })
  const effectiveStrategyQuery = useQuery({
    queryKey: ['runtime-default-strategy-effective', fakeUser],
    queryFn: () => getEffectiveRuntimeStrategyDefault(fakeUser),
    enabled: open,
  })

  const profiles = useMemo(
    () => profileVersionsQuery.data?.flatMap((page) => page.items) ?? [],
    [profileVersionsQuery.data],
  )
  const profileByKey = useMemo(() => new Map(profiles.map((profile) => [profileKey(profile), profile])), [profiles])
  const profileOptions = profiles
    .filter((profile) => profile.status === 'PUBLISHED' && profile.engine_available)
    .map((profile) => ({
      value: profileKey(profile),
      label: `${profile.engine_name} · ${profile.id} · v${profile.version}`,
    }))
  const routes = routesQuery.data?.items ?? []
  const routeOptions = routes
    .filter((route) => route.status === 'ACTIVE')
    .map((route) => ({ value: route.route_id, label: `${route.alias} · ${route.profile.model_name}` }))

  useEffect(() => {
    const revision = configQuery.data?.revision
    if (!revision) {
      setMode('INHERIT')
      setProfileValue(undefined)
      setRouteValue(undefined)
      setReasoningMode('INHERIT')
      setReasoningEffort('INHERIT')
      setResponseVerbosity('INHERIT')
      setReasoningBudget(null)
      setWorkspaceEnabled(false)
      const inheritedPolicy = configQuery.data?.effective_execution_isolation_policy
      setIsolationOverride(false)
      if (inheritedPolicy) {
        setIsolationMode(inheritedPolicy.mode)
        setReuseScope(inheritedPolicy.reuse_scope)
        setProviderKind(inheritedPolicy.provider_kind)
        setRuntimeClass(inheritedPolicy.runtime_class)
        setTrustedCapabilities(inheritedPolicy.trusted_capabilities)
        setMaxActiveUserSandboxes(inheritedPolicy.max_active_sandboxes_per_user)
        setMaxActiveTenantSandboxes(inheritedPolicy.max_active_sandboxes_per_tenant)
        setIdleTtlSeconds(inheritedPolicy.idle_ttl_seconds)
        setCpuLimitMillis(inheritedPolicy.cpu_limit_millis)
        setMemoryLimitMb(inheritedPolicy.memory_limit_mb)
        setMaxExecutionSeconds(inheritedPolicy.max_execution_seconds)
        setNetworkPolicy(inheritedPolicy.network_policy)
      }
      return
    }
    setMode(revision.mode)
    setProfileValue(
      revision.execution_profile_id && revision.execution_profile_version
        ? `${revision.execution_profile_id}#${revision.execution_profile_version}`
        : undefined,
    )
    setRouteValue(revision.model_route_id ?? undefined)
    const options = (revision.runtime_options ?? {}) as RuntimeOptions
    setReasoningMode(options.reasoning_mode ?? 'INHERIT')
    setReasoningEffort(options.reasoning_effort ?? 'INHERIT')
    setResponseVerbosity(options.response_verbosity ?? 'INHERIT')
    setReasoningBudget(options.reasoning_budget_tokens ?? null)
    setWorkspaceEnabled(Boolean(revision.workspace_profile_id))
    const policy = revision.execution_isolation_policy
      ?? configQuery.data?.effective_execution_isolation_policy
    setIsolationOverride(Boolean(revision.execution_isolation_policy))
    if (policy) {
      setIsolationMode(policy.mode)
      setReuseScope(policy.reuse_scope)
      setProviderKind(policy.provider_kind)
      setRuntimeClass(policy.runtime_class)
      setTrustedCapabilities(policy.trusted_capabilities)
      setMaxActiveUserSandboxes(policy.max_active_sandboxes_per_user)
      setMaxActiveTenantSandboxes(policy.max_active_sandboxes_per_tenant)
      setIdleTtlSeconds(policy.idle_ttl_seconds)
      setCpuLimitMillis(policy.cpu_limit_millis)
      setMemoryLimitMb(policy.memory_limit_mb)
      setMaxExecutionSeconds(policy.max_execution_seconds)
      setNetworkPolicy(policy.network_policy)
    }
  }, [configQuery.data])

  useEffect(() => {
    const policy = workspacePolicyQuery.data
    if (!policy) return
    setWorkspaceEnabled(policy.files)
    setWorkspaceOperations(policy.file_operations)
    setWorkspaceExtensions(policy.allowed_extensions.join(', '))
    setWorkspaceMaxFileBytes(policy.max_file_bytes)
    setWorkspaceMaxFiles(policy.max_files)
    setWorkspaceMaxTotalBytes(policy.max_total_bytes)
    setWorkspaceRecoveryDays(policy.delete_recovery_days)
  }, [workspacePolicyQuery.data])

  useEffect(() => {
    setFormError(null)
  }, [open, deploymentId])

  const saveMutation = useMutation({
    mutationFn: async ({ createAfterSave }: { createAfterSave: boolean }) => {
      if (!deploymentId || !configQuery.data) throw new Error('运行配置尚未读取完成')
      const runtime_options: RuntimeOptions = {
        ...(reasoningMode !== 'INHERIT' ? { reasoning_mode: reasoningMode } : {}),
        ...(reasoningEffort !== 'INHERIT' ? { reasoning_effort: reasoningEffort } : {}),
        ...(responseVerbosity !== 'INHERIT' ? { response_verbosity: responseVerbosity } : {}),
        ...(reasoningBudget !== null ? { reasoning_budget_tokens: reasoningBudget } : {}),
      }
      if (mode === 'OVERRIDE' && !profileValue && !routeValue && Object.keys(runtime_options).length === 0 && !workspaceEnabled && !isolationOverride) {
        throw new Error('请选择一个员工覆盖项或设置回答策略；未选择的维度会继承默认。')
      }
      const useProfileOverride = mode === 'OVERRIDE' && Boolean(profileValue)
      const useModelOverride = mode === 'OVERRIDE' && Boolean(routeValue)
      const profile = useProfileOverride ? decodeProfileKey(profileValue) : { id: null, version: null }
      if (useProfileOverride && (!profile.id || !profile.version)) throw new Error('请选择精确的 ExecutionProfile 版本。')
      if (useModelOverride && !routeValue) throw new Error('请选择 ModelRoute。')
      if (reasoningUnsupported) throw new Error('当前引擎或模型尚未声明深度思考能力，不能保存该策略。')
      const input = {
        expected_config_version: configQuery.data.runtime_config_version,
        mode,
        execution_profile_id: profile.id,
        execution_profile_version: profile.version,
        model_route_id: useModelOverride ? routeValue : null,
        ...(Object.keys(runtime_options).length > 0 ? { runtime_options } : {}),
        execution_isolation_policy: isolationOverride
          ? {
              version: configQuery.data.effective_execution_isolation_policy?.version ?? 1,
              mode: isolationMode,
              reuse_scope: reuseScope,
              provider_kind: providerKind,
              runtime_class: runtimeClass,
              trusted_capabilities: isolationMode === 'TRUSTED_WORKER' ? trustedCapabilities : [],
              max_active_sandboxes_per_user: maxActiveUserSandboxes,
              max_active_sandboxes_per_tenant: maxActiveTenantSandboxes,
              idle_ttl_seconds: idleTtlSeconds,
              cpu_limit_millis: cpuLimitMillis,
              memory_limit_mb: memoryLimitMb,
              max_execution_seconds: maxExecutionSeconds,
              network_policy: networkPolicy,
            } satisfies ExecutionIsolationPolicy
          : null,
      }
      if (workspaceEnabled) {
        const extensions = workspaceExtensions.split(',').map((item) => item.trim().toLowerCase()).filter(Boolean)
        if (!extensions.length || extensions.some((item) => !/^\.[a-z0-9]{1,12}$/.test(item))) {
          throw new Error('文件扩展名请使用逗号分隔的 .md、.csv 等后缀。')
        }
        if (!workspaceOperations.includes('read') || !workspaceOperations.some((operation) => ['create', 'edit', 'delete'].includes(operation))) {
          throw new Error('启用文件工作区时需允许读取，并至少允许创建、编辑或删除其中一项。')
        }
        const policy = await createDeploymentWorkspaceProfile(deploymentId, {
          files: true, file_operations: workspaceOperations, allowed_extensions: extensions,
          max_file_bytes: workspaceMaxFileBytes, max_files: workspaceMaxFiles,
          max_total_bytes: workspaceMaxTotalBytes, delete_recovery_days: workspaceRecoveryDays,
        }, fakeUser)
        Object.assign(input, { workspace_profile_id: policy.workspace_profile_id, workspace_profile_version: policy.workspace_profile_version })
      } else {
        Object.assign(input, { workspace_profile_id: null, workspace_profile_version: null })
      }
      return saveDeploymentRuntimeConfig(deploymentId, input, fakeUser)
    },
    onSuccess: async (_value, variables) => {
      setFormError(null)
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['deployment-runtime-config', fakeUser, deploymentId] }),
        queryClient.invalidateQueries({ queryKey: ['workbench-employees', fakeUser] }),
        queryClient.invalidateQueries({ queryKey: ['deployments', fakeUser] }),
      ])
      message.success('员工运行配置已保存；新 Session 会使用该修订。')
      onSaved()
      if (variables.createAfterSave) onSavedAndCreate?.()
    },
    onError: (error) => setFormError(error instanceof Error ? error.message : '运行配置保存失败'),
  })

  const loading = [
    configQuery.isPending,
    profilesQuery.isPending,
    routesQuery.isPending,
    providersQuery.isPending,
    effectiveEngineQuery.isPending,
    effectiveRouteQuery.isPending,
    effectiveStrategyQuery.isPending,
    sandboxProvidersQuery.isPending,
    profileRows.length > 0 && profileVersionsQuery.isPending,
    Boolean(configQuery.data?.revision?.workspace_profile_id) && workspacePolicyQuery.isPending,
  ].some(Boolean)
  const queryError = [
    configQuery.error,
    profilesQuery.error,
    profileVersionsQuery.error,
    workspacePolicyQuery.error,
    routesQuery.error,
    providersQuery.error,
    sandboxProvidersQuery.error,
    effectiveEngineQuery.error,
    effectiveRouteQuery.error,
    effectiveStrategyQuery.error,
  ].find(Boolean)

  const selectedProfile = profileValue ? profileByKey.get(profileValue) : undefined
  const selectedRoute = routes.find((route) => route.route_id === routeValue)
  const effectiveProfile = effectiveEngineQuery.data?.profile
  const effectiveRoute = effectiveRouteQuery.data?.route
  const resolvedProfile = selectedProfile ?? profiles.find((profile) => profile.id === effectiveProfile?.profile_id && profile.version === effectiveProfile.version)
  const resolvedRoute = selectedRoute ?? routes.find((route) => route.route_id === effectiveRoute?.route_id)
  const effectiveStrategy = effectiveStrategyQuery.data?.runtime_options ?? {}
  const revision = configQuery.data?.revision
  const legacyApprovalName = revision?.approval_policy?.name
  const selectedProfileUnsupported = selectedProfile?.runtime_policy_supported === false
  const hasUnsupportedLegacyOverrides = Boolean(
    revision && (
      revision.sandbox_profile_id
      || (Array.isArray(revision.approval_policy?.require_approval_for)
        && revision.approval_policy.require_approval_for.length > 0)
      || (typeof legacyApprovalName === 'string' && legacyApprovalName !== 'none')
    ),
  )
  const provider = providersQuery.data?.items.find((item) => item.engine_name === resolvedProfile?.engine_name)
  const reasoningUnsupported = reasoningMode === 'DEEP'
    && provider
    && provider.capabilities.reasoning !== true
  const incompatible = Boolean(
    resolvedProfile && resolvedRoute && provider
    && !provider.supported_model_protocols.includes(resolvedRoute.profile.protocol ?? ''),
  )
  const unavailableClaude = providersQuery.data?.items.some((item) => item.engine_name === 'claude_code') !== true
  const availableSandboxOptions = (sandboxProvidersQuery.data?.items ?? [])
    .filter((item) => item.provider_kind !== 'FAKE')
  const sandboxCandidates = [
    { provider_kind: 'DOCKER', runtime_class: 'runc' },
    { provider_kind: 'DOCKER', runtime_class: 'runsc' },
    { provider_kind: 'KUBERNETES', runtime_class: 'runsc' },
    { provider_kind: 'CUBESANDBOX', runtime_class: 'cubesandbox-vm' },
  ]
  const sandboxOptions: SandboxProviderOption[] = [
    ...sandboxCandidates.map((candidate) => availableSandboxOptions.find(
      (item) => item.provider_kind === candidate.provider_kind && item.runtime_class === candidate.runtime_class,
    ) ?? {
      ...candidate,
      status: 'unavailable' as const,
      reason: candidate.provider_kind === 'DOCKER'
        ? 'Docker runc 本机链路已验证；当前部署 Runtime attestation 未启用'
        : candidate.provider_kind === 'KUBERNETES'
          ? 'Kubernetes 未部署'
          : 'CubeSandbox 待评估',
      capabilities: {
        persistent_workspace_mount: false,
        network_policy: false,
        resource_limits: false,
        supports_reuse: false,
        runtime_execution: false,
        supported_network_policies: [],
      },
    }),
    ...availableSandboxOptions.filter((item) => !sandboxCandidates.some(
      (candidate) => candidate.provider_kind === item.provider_kind && candidate.runtime_class === item.runtime_class,
    )),
  ]
  const sandboxProviderKinds = [...new Set(sandboxOptions.map((item) => item.provider_kind))]
  const sandboxRuntimeOptions = sandboxOptions.filter(
    (item) => providerKind === 'AUTO' || item.provider_kind === providerKind,
  )
  const selectedSandboxBackendAvailable = sandboxOptions.some(
    (item) => item.status === 'available'
      && item.runtime_class === runtimeClass
      && item.capabilities.runtime_execution
      && item.capabilities.supported_network_policies.includes(networkPolicy),
  )
  const workerModeAllowed = configQuery.data?.effective_execution_isolation_policy?.mode
    === 'TRUSTED_WORKER'

  return (
    <Modal
      className="deployment-runtime-config-modal"
      title={<span>运行配置{employeeName ? ` · ${employeeName}` : ''}</span>}
      open={open}
      onCancel={onClose}
      width={760}
      destroyOnHidden
      footer={(
        <Space>
          <Button onClick={onClose}>关闭</Button>
          {canEdit && <Button loading={saveMutation.isPending} disabled={loading || Boolean(queryError)} onClick={() => saveMutation.mutate({ createAfterSave: true })}>保存并新建对话</Button>}
          {canEdit && <Button type="primary" loading={saveMutation.isPending} disabled={loading || Boolean(queryError)} onClick={() => saveMutation.mutate({ createAfterSave: false })}>保存配置</Button>}
        </Space>
      )}
    >
      {loading ? (
        <div className="management-loading"><Spin /><span>正在读取员工运行配置</span></div>
      ) : queryError ? (
        <Alert type="error" showIcon message="无法读取运行配置" description={(queryError as Error).message} action={<Button onClick={() => {
          void Promise.all([
            configQuery.refetch(), profilesQuery.refetch(), profileVersionsQuery.refetch(),
            workspacePolicyQuery.refetch(),
            sandboxProvidersQuery.refetch(),
            routesQuery.refetch(), providersQuery.refetch(), effectiveEngineQuery.refetch(),
            effectiveRouteQuery.refetch(), effectiveStrategyQuery.refetch(),
          ])
        }}>重试</Button>} />
      ) : (
        <div className="deployment-runtime-config-content">
          {!canEdit && <Alert type="info" showIcon message="只读运行配置" description="当前身份可以查看配置来源；修改请联系租户管理员。" />}
          <div className="deployment-runtime-dialog-context">
            <Tag>{currentIdentity.tenantName}</Tag>
            <Tag color={configQuery.data?.deployment_status === 'ACTIVE' ? 'success' : 'default'}>
              Deployment · {configQuery.data?.deployment_status === 'PENDING_CONFIGURATION' ? '待配置' : configQuery.data?.deployment_status === 'DISABLED' ? '已停用' : '活动'}
            </Tag>
          </div>
          {configQuery.data?.runtime_config_version !== null && configQuery.data?.runtime_config_version !== undefined && (
            <div className="deployment-runtime-current-revision"><Tag color="blue">配置修订 v{configQuery.data.runtime_config_version}</Tag><Text type="secondary">保存只影响新建的 Session；当前对话中的 Session 继续使用原快照。</Text></div>
          )}
          {hasUnsupportedLegacyOverrides && (
            <Alert type="warning" showIcon message="当前修订包含未接入 Worker 的环境扩展字段" description="Sandbox 或附加审批策略不会被本阶段 Runtime 消费；保存本表单会在下一修订中清除这些字段。" />
          )}
          {selectedProfileUnsupported && (
            <Alert type="warning" showIcon message="当前 Profile 含未接入 Worker 的环境策略" description="请改选一个只配置引擎的 Profile，或先在“运行环境”创建同 ID 新版本并清除历史字段。" />
          )}

          <section className="deployment-workspace-policy" aria-labelledby="deployment-workspace-policy-title">
            <div className="deployment-workspace-policy-heading">
              <div><Text strong id="deployment-workspace-policy-title">会话文件工作区</Text><Text type="secondary">配置员工可创建、编辑和删除的文件范围。</Text></div>
              <Checkbox checked={workspaceEnabled} disabled={!canEdit} onChange={(event) => setWorkspaceEnabled(event.target.checked)}>启用</Checkbox>
            </div>
            <Alert type="info" showIcon message="删除权限仅作用于当前会话工作区" description="员工仅在用户明确要求时软删除当前会话中的文件；文件可在恢复期内恢复，已交付 Artifact 保持只读。" />
            <div className="deployment-workspace-policy-grid">
              <label>允许的文件操作<Checkbox.Group disabled={!canEdit || !workspaceEnabled} options={[
                { label: '读取', value: 'read' }, { label: '创建', value: 'create' }, { label: '编辑', value: 'edit' }, { label: '删除（可恢复）', value: 'delete' },
              ]} value={workspaceOperations} onChange={(values) => setWorkspaceOperations(values.map(String))} /></label>
              <label>允许的扩展名<Input aria-label="允许的扩展名" disabled={!canEdit || !workspaceEnabled} value={workspaceExtensions} onChange={(event) => setWorkspaceExtensions(event.target.value)} /></label>
              <label>单文件上限（字节）<InputNumber aria-label="单文件上限（字节）" min={1} max={104857600} disabled={!canEdit || !workspaceEnabled} value={workspaceMaxFileBytes} onChange={(value) => setWorkspaceMaxFileBytes(Number(value ?? 1))} /></label>
              <label>文件数量上限<InputNumber aria-label="文件数量上限" min={1} max={10000} disabled={!canEdit || !workspaceEnabled} value={workspaceMaxFiles} onChange={(value) => setWorkspaceMaxFiles(Number(value ?? 1))} /></label>
              <label>总空间上限（字节）<InputNumber aria-label="总空间上限（字节）" min={1} max={1073741824} disabled={!canEdit || !workspaceEnabled} value={workspaceMaxTotalBytes} onChange={(value) => setWorkspaceMaxTotalBytes(Number(value ?? 1))} /></label>
              <label>删除恢复期（天）<InputNumber aria-label="删除恢复期（天）" min={1} max={30} disabled={!canEdit || !workspaceEnabled || !workspaceOperations.includes('delete')} value={workspaceRecoveryDays} onChange={(value) => setWorkspaceRecoveryDays(Number(value ?? 1))} /></label>
            </div>
            <Text type="secondary">每次保存会生成新的策略版本，只作用于之后创建的 Session。当前租户成员只能查看。</Text>
          </section>

          <section className="deployment-isolation-policy" aria-labelledby="deployment-isolation-policy-title">
            <div className="deployment-workspace-policy-heading">
              <div>
                <Text strong id="deployment-isolation-policy-title">执行隔离策略</Text>
                <Text type="secondary">Worker 是调度节点；Run 的代码和文件操作按此策略进入沙箱。</Text>
              </div>
            </div>
            <div role="group" aria-label="执行隔离策略来源">
              <Radio.Group
                value={isolationOverride ? 'OVERRIDE' : 'INHERIT'}
                disabled={!canEdit}
                onChange={(event) => setIsolationOverride(event.target.value === 'OVERRIDE')}
              >
                <Radio value="INHERIT">继承租户默认</Radio>
                <Radio value="OVERRIDE">覆盖员工策略</Radio>
              </Radio.Group>
            </div>
            {!isolationOverride ? (
              <div className="deployment-isolation-inherited">
                <strong>
                  {configQuery.data?.effective_execution_isolation_policy?.mode === 'TRUSTED_WORKER'
                    ? '受信 Worker（无沙箱）'
                    : configQuery.data?.effective_execution_isolation_policy?.mode === 'AUTO_CAPABILITY'
                      ? '按能力自动选择'
                      : '必须使用沙箱'}
                  {' · '}
                  {configQuery.data?.effective_execution_isolation_policy?.reuse_scope}
                </strong>
                <Text type="secondary">
                  来源：{configQuery.data?.execution_isolation_policy_source} · 租户默认修订 {configQuery.data?.tenant_execution_isolation_policy_version ?? '平台默认'}
                </Text>
              </div>
            ) : (
              <>
                <label className="deployment-isolation-label">执行方式</label>
                <Radio.Group
                  aria-label="执行方式"
                  value={isolationMode}
                  disabled={!canEdit}
                  onChange={(event) => setIsolationMode(event.target.value)}
                >
                  <Radio value="AUTO_CAPABILITY">按能力自动选择</Radio>
                  <Radio value="TRUSTED_WORKER" disabled={!canEdit || !workerModeAllowed}>受信 Worker</Radio>
                  <Radio value="SANDBOX_REQUIRED">必须使用沙箱</Radio>
                </Radio.Group>
                {isolationMode === 'AUTO_CAPABILITY' && (
                  <Alert
                    type="info"
                    showIcon
                    message="服务端根据已解析能力选择隔离"
                    description="纯模型和固定只读能力可使用受限 Worker；Workspace、MCP、代码、写操作及未知能力仍必须进入已验收沙箱。"
                  />
                )}
                {isolationMode === 'TRUSTED_WORKER' ? (
                  <>
                    <Alert
                      type="warning"
                      showIcon
                      message="无沙箱模式只能使用平台审核的固定只读能力"
                      description="任意代码、命令、用户文件、MCP、依赖安装和未知工具都会被服务端拒绝。Worker 不接收宿主路径或长期凭据。"
                    />
                    <label className="deployment-isolation-label">允许的受信能力</label>
                    <Checkbox.Group
                      disabled={!canEdit}
                      options={[
                        { label: '工作流运行状态查询', value: 'workflow.status.read' },
                        { label: '员工目录查询', value: 'employee.directory.read' },
                        { label: '数据目录查询', value: 'data.catalog.read' },
                      ]}
                      value={trustedCapabilities}
                      onChange={(values) => setTrustedCapabilities(values.map(String))}
                    />
                    <Text type="secondary">只显示平台固定白名单；不能添加自定义工具或插件。</Text>
                  </>
                ) : (
                  <>
                    <label className="deployment-isolation-label">沙箱复用范围</label>
                    <Radio.Group
                      aria-label="沙箱复用范围"
                      value={reuseScope}
                      disabled={!canEdit}
                      onChange={(event) => setReuseScope(event.target.value)}
                    >
                      <Radio value="PER_USER">同一用户复用</Radio>
                      <Radio value="PER_CONVERSATION">每个 Conversation 独立</Radio>
                      <Radio value="PER_RUN">每轮 Run 新建</Radio>
                    </Radio.Group>
                    {reuseScope === 'PER_USER' && (
                      <Alert
                        type="warning"
                        showIcon
                        message="同一用户的不同 Conversation 会共享沙箱运行状态"
                        description="该用户可访问其不同 Conversation 的工作区文件，且运行进程和临时状态共享；其他用户/租户仍隔离。要求对话间文件隔离时请选择“每个 Conversation 独立”。"
                      />
                    )}
                    <div className="deployment-isolation-grid">
                      <label>
                        沙箱后端
                        <Select
                          aria-label="沙箱后端"
                          value={providerKind}
                          disabled={!canEdit}
                          onChange={(value) => setProviderKind(value)}
                          options={[
                            { value: 'AUTO', label: '自动选择已验收后端' },
                            ...sandboxProviderKinds.map((kind) => {
                              const entries = sandboxOptions.filter((item) => item.provider_kind === kind)
                              const available = entries.some((item) => item.status === 'available' && item.capabilities.runtime_execution)
                              const reason = entries[0]?.reason ?? '后端未部署'
                              return {
                                value: kind,
                                label: sandboxProviderLabel(kind) + ' · ' + (available ? '可用' : reason),
                                disabled: !available,
                              }
                            }),
                          ]}
                        />
                      </label>
                      <label>
                        执行运行时
                        <Select
                          aria-label="执行运行时"
                          value={runtimeClass}
                          disabled={!canEdit}
                          onChange={(value) => setRuntimeClass(value)}
                          options={[...new Set(sandboxRuntimeOptions.map((item) => item.runtime_class))].map((runtime) => {
                            const ready = sandboxRuntimeOptions.some((item) =>
                              item.runtime_class === runtime
                              && item.status === 'available'
                              && item.capabilities.runtime_execution
                              && item.capabilities.supported_network_policies.includes(networkPolicy),
                            )
                            return { value: runtime, label: runtime + ' · ' + (ready ? '可用' : '待验证'), disabled: !ready }
                          })}
                        />
                      </label>
                      <label>
                        网络策略
                        <Select
                          aria-label="网络策略"
                          value={networkPolicy}
                          disabled={!canEdit}
                          onChange={(value) => setNetworkPolicy(value)}
                          options={([
                            { value: 'default-deny', label: '默认拒绝' },
                            { value: 'model-gateway', label: '仅模型网关' },
                            { value: 'approved-egress', label: '管理员批准的出网' },
                          ] as const).map((option) => ({
                            ...option,
                            disabled: option.value !== 'default-deny' && !sandboxRuntimeOptions.some(
                              (item) => item.status === 'available'
                                && item.capabilities.runtime_execution
                                && item.capabilities.supported_network_policies.includes(option.value),
                            ),
                          }))}
                        />
                      </label>
                      <label>每用户活动沙箱上限<InputNumber aria-label="每用户活动沙箱上限" min={1} max={8} value={maxActiveUserSandboxes} disabled={!canEdit} onChange={(value) => setMaxActiveUserSandboxes(Number(value ?? 1))} /></label>
                      <label>每租户活动沙箱上限<InputNumber aria-label="每租户活动沙箱上限" min={1} max={1000} value={maxActiveTenantSandboxes} disabled={!canEdit} onChange={(value) => setMaxActiveTenantSandboxes(Number(value ?? 1))} /></label>
                      <label>空闲回收时间（秒）<InputNumber aria-label="空闲回收时间（秒）" min={0} max={86400} value={idleTtlSeconds} disabled={!canEdit || reuseScope === 'PER_RUN'} onChange={(value) => setIdleTtlSeconds(Number(value ?? 0))} /></label>
                      <label>CPU 上限（毫核）<InputNumber aria-label="CPU 上限（毫核）" min={100} max={64000} value={cpuLimitMillis} disabled={!canEdit} onChange={(value) => setCpuLimitMillis(Number(value ?? 100))} /></label>
                      <label>内存上限（MB）<InputNumber aria-label="内存上限（MB）" min={128} max={131072} value={memoryLimitMb} disabled={!canEdit} onChange={(value) => setMemoryLimitMb(Number(value ?? 128))} /></label>
                      <label>最长运行时间（秒）<InputNumber aria-label="最长运行时间（秒）" min={1} max={86400} value={maxExecutionSeconds} disabled={!canEdit} onChange={(value) => setMaxExecutionSeconds(Number(value ?? 1))} /></label>
                    </div>
                    {!selectedSandboxBackendAvailable && (
                      <Alert
                        type="warning"
                        showIcon
                        message="当前没有通过验收的真实沙箱执行后端"
                        description="可以保存自动选择策略；Run 会排队或显示可用性错误，不会退回 Worker 宿主机。"
                      />
                    )}
                    <div className="deployment-sandbox-provider-status" aria-label="沙箱后端部署状态">
                      {sandboxOptions.length === 0 ? (
                        <Text type="secondary">未发现已注册的真实 Sandbox Provider。</Text>
                      ) : sandboxOptions.map((item) => (
                        <div key={item.provider_kind + '-' + item.runtime_class}>
                          <strong>{sandboxProviderLabel(item.provider_kind)} · {item.runtime_class}</strong>
                          <Tag color={item.status === 'available' && item.capabilities.runtime_execution ? 'success' : 'default'}>
                            {item.status === 'available' && item.capabilities.runtime_execution ? '可用' : '未接入/待验证'}
                          </Tag>
                          <Text type="secondary">{item.reason}</Text>
                        </div>
                      ))}
                    </div>
                  </>
                )}
                {!workerModeAllowed && (
                  <Text type="secondary">当前租户/平台默认要求沙箱；Deployment 只能继承或提高隔离级别。</Text>
                )}
              </>
            )}
            <Text type="secondary">策略保存后仅作用于新 Run；RunSnapshot 固定执行方式和 Provider，旧 Run 不随配置变化。</Text>
          </section>

          {mode === 'OVERRIDE' ? (
            <div className="runtime-resource-card">
              <Text strong>运行资源</Text>
              <Text type="secondary">ExecutionProfile 与 ModelRoute 分开选择；更换引擎不会替换模型。</Text>
              <div className="deployment-runtime-override-fields">
                <div className="deployment-runtime-field">
                  <label htmlFor="employee-runtime-profile">执行引擎（ExecutionProfile）</label>
                  <select
                    id="employee-runtime-profile"
                    className="deployment-runtime-select"
                    aria-label="执行引擎（ExecutionProfile）"
                    value={profileValue ?? ''}
                    onChange={(event) => setProfileValue(event.target.value || undefined)}
                    disabled={!canEdit}
                  >
                    <option value="">继承默认引擎</option>
                    {profileOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                  </select>
                </div>
                <div className="deployment-runtime-field">
                  <label htmlFor="employee-runtime-route">模型（ModelRoute）</label>
                  <select
                    id="employee-runtime-route"
                    className="deployment-runtime-select"
                    aria-label="模型（ModelRoute）"
                    value={routeValue ?? ''}
                    onChange={(event) => setRouteValue(event.target.value || undefined)}
                    disabled={!canEdit}
                  >
                    <option value="">继承默认模型</option>
                    {routeOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                  </select>
                </div>
              </div>
            </div>
          ) : (
            <div className="deployment-runtime-inherit-preview">
              <strong>{effectiveProfile ? `${effectiveProfile.engine_name} · Profile v${effectiveProfile.version}` : '尚未设置默认引擎'}</strong>
              <span>引擎来源：{effectiveEngineQuery.data?.source ?? '无来源'}</span>
              <p>模型来源：{effectiveRoute ? `${effectiveRoute.alias} · ${effectiveRoute.model_name}` : '尚未设置'} · {effectiveRouteQuery.data?.source ?? '无来源'}</p>
              <span>优先级：Deployment 字段 → 个人默认 → 租户默认 → 平台/系统</span>
            </div>
          )}

          <RuntimeStrategyPanel
            mode={mode}
            canEdit={canEdit}
            draft={mode === 'OVERRIDE' ? {
              ...(reasoningMode !== 'INHERIT' ? { reasoning_mode: reasoningMode } : {}),
              ...(reasoningEffort !== 'INHERIT' ? { reasoning_effort: reasoningEffort } : {}),
              ...(responseVerbosity !== 'INHERIT' ? { response_verbosity: responseVerbosity } : {}),
              ...(reasoningBudget !== null ? { reasoning_budget_tokens: reasoningBudget } : {}),
            } : {}}
            effective={effectiveStrategy}
            source={effectiveStrategyQuery.data?.source}
            engineLabel={resolvedProfile ? `${resolvedProfile.engine_name} · Profile v${resolvedProfile.version}` : '尚未设置'}
            routeLabel={resolvedRoute ? `${resolvedRoute.alias} · ${resolvedRoute.profile.model_name}` : '尚未设置'}
            configVersion={configQuery.data?.runtime_config_version}
            capabilities={provider?.capabilities}
            reasoningUnsupported={Boolean(reasoningUnsupported)}
            incompatible={incompatible}
            onModeChange={(nextMode) => {
              setMode(nextMode)
              if (nextMode === 'INHERIT') {
                setProfileValue(undefined)
                setRouteValue(undefined)
                setReasoningMode('INHERIT')
                setReasoningEffort('INHERIT')
                setResponseVerbosity('INHERIT')
                setReasoningBudget(null)
              }
            }}
            onChange={(value) => {
              setReasoningMode(value.reasoning_mode ?? 'INHERIT')
              setReasoningEffort(value.reasoning_effort ?? 'INHERIT')
              setResponseVerbosity(value.response_verbosity ?? 'INHERIT')
              setReasoningBudget(value.reasoning_budget_tokens ?? null)
            }}
          />

          {unavailableClaude && <Text className="deployment-runtime-provider-note" type="secondary">Claude Code 当前未注册适配器，因此不会出现在可选引擎中。</Text>}
          {formError && <Alert type="error" showIcon message="运行配置未保存" description={formError} />}
          {saveMutation.isError && !formError && <Alert type="error" showIcon message="运行配置保存失败" description={(saveMutation.error as Error).message} />}
          <div className="deployment-runtime-footer-note"><Text type="secondary">Run 会固定自己的 Engine、ModelRoute 与两个来源。已建立的对话不随本次修改切换运行环境。</Text></div>
        </div>
      )}
    </Modal>
  )
}
