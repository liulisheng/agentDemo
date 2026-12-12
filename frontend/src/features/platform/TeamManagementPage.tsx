import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Empty, Input, Modal, Spin, Tag, Typography, message } from 'antd'

import { createTeam, getTeam, listTeams } from '../../api/client'
import type { TeamVersionSummary } from '../../api/client'
import { useTenantContext } from '../management/TenantContext'
import { TeamConfigurationEditor } from './TeamConfigurationEditor'

const { Paragraph, Text, Title } = Typography

function versionKey(team: TeamVersionSummary): string {
  return `${team.team_id}:${team.version}`
}

interface TeamGroup {
  team_id: string
  name: string
  versions: TeamVersionSummary[]
}

function groupVersions(versions: TeamVersionSummary[]): TeamGroup[] {
  const groups = new Map<string, TeamGroup>()
  versions.forEach((version) => {
    const group = groups.get(version.team_id) ?? { team_id: version.team_id, name: version.name, versions: [] }
    group.versions.push(version)
    groups.set(version.team_id, group)
  })
  return [...groups.values()].map((group) => ({
    ...group,
    versions: [...group.versions].sort((left, right) => right.version - left.version),
  }))
}

function preferredVersion(group: TeamGroup): TeamVersionSummary {
  return group.versions.find((version) => version.status === 'DRAFT')
    ?? group.versions.find((version) => version.status === 'PUBLISHED')
    ?? group.versions[0]!
}

function versionStatusLabel(status: string): string {
  if (status === 'PUBLISHED') return '已发布'
  if (status === 'DRAFT') return '草稿'
  return '历史版本'
}

/** 租户团队目录与 TeamVersion 配置入口；运行中的对话仍固定原版本。 */
export function TeamManagementPage() {
  const { fakeUser, currentIdentity } = useTenantContext()
  const queryClient = useQueryClient()
  const [selectedTeamId, setSelectedTeamId] = useState<string | null>(null)
  const [selectedVersionKey, setSelectedVersionKey] = useState<string | null>(null)
  const [teamSearch, setTeamSearch] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const [newTeamName, setNewTeamName] = useState('')

  const teamsQuery = useQuery({
    queryKey: ['team-management-list', fakeUser],
    queryFn: () => listTeams(fakeUser),
    refetchInterval: 10000,
  })
  const teams = teamsQuery.data?.items ?? []
  const teamGroups = useMemo(() => groupVersions(teams), [teams])
  const selectedGroup = teamGroups.find((group) => group.team_id === selectedTeamId)
    ?? teamGroups.find((group) => group.versions.some((version) => version.status === 'DRAFT'))
    ?? teamGroups[0]
    ?? null
  const selectedTeam = selectedGroup
    ? selectedGroup.versions.find((version) => versionKey(version) === selectedVersionKey) ?? preferredVersion(selectedGroup)
    : null
  const filteredTeamGroups = useMemo(() => {
    const query = teamSearch.trim().toLocaleLowerCase()
    return query ? teamGroups.filter((group) => group.name.toLocaleLowerCase().includes(query)) : teamGroups
  }, [teamGroups, teamSearch])
  const canManage = teamsQuery.data?.permissions?.can_manage ?? currentIdentity.roleName === '管理员'
  const detailQuery = useQuery({
    queryKey: ['team-management-detail', fakeUser, selectedTeam?.team_id, selectedTeam?.version],
    queryFn: () => getTeam(selectedTeam!.team_id, selectedTeam!.version, fakeUser),
    enabled: Boolean(selectedTeam),
  })
  const team = detailQuery.data ?? selectedTeam

  const createMutation = useMutation({
    mutationFn: (name: string) => createTeam(name, fakeUser),
    onSuccess: async (created) => {
      setCreateOpen(false)
      setNewTeamName('')
      setSelectedTeamId(created.team_id)
      setSelectedVersionKey(`${created.team_id}:${created.version}`)
      await queryClient.invalidateQueries({ queryKey: ['team-management-list', fakeUser] })
      await queryClient.invalidateQueries({ queryKey: ['team-management-detail', fakeUser] })
      message.success('团队草稿已创建，继续配置成员与策略')
    },
    onError: (error) => message.error(error instanceof Error ? error.message : '创建团队失败，请重试'),
  })

  async function refreshTeam() {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['team-management-list', fakeUser] }),
      queryClient.invalidateQueries({ queryKey: ['team-management-detail', fakeUser] }),
    ])
  }

  return (
    <section className="management-page team-management-page" aria-label="团队管理">
      <div className="team-management-heading">
        <div>
          <Title level={2}>团队管理</Title>
          <Paragraph>管理团队成员、执行环境与发布版本。已创建的团队对话继续使用创建时绑定的版本。</Paragraph>
        </div>
        {canManage && <Button type="primary" onClick={() => setCreateOpen(true)}>新建团队</Button>}
      </div>

      {teamsQuery.isError && <Alert className="team-management-page-error" type="error" showIcon message="团队列表读取失败" description="当前团队与版本未发生变化，请重试。" action={<Button aria-label="重试读取团队列表" onClick={() => void teamsQuery.refetch()}>重试</Button>} />}
      {teamsQuery.isLoading ? <div className="team-management-loading"><Spin /><Text>正在读取团队与版本…</Text></div> : !teamsQuery.data ? null : !teamGroups.length ? (
        <Card className="team-management-empty"><Empty description={canManage ? '当前租户还没有团队。创建团队草稿后，可添加员工 Deployment 并配置 Router、Finalizer。' : '当前租户还没有可查看的团队。'}>{canManage && <Button type="primary" onClick={() => setCreateOpen(true)}>创建第一个团队</Button>}</Empty></Card>
      ) : (
        <div className="team-management-layout">
          <nav className="team-management-list" aria-label="租户团队目录">
            <div className="team-management-list-head"><div><strong>团队目录</strong><Text type="secondary">{teamGroups.length} 个团队</Text></div></div>
            <Input type="search" aria-label="搜索团队" allowClear value={teamSearch} onChange={(event) => setTeamSearch(event.target.value)} placeholder="搜索团队名称" />
            <div className="team-management-items">
            {filteredTeamGroups.map((group) => {
              const preferred = preferredVersion(group)
              const draftsCount = group.versions.filter((version) => version.status === 'DRAFT').length
              const status = draftsCount ? 'DRAFT' : preferred.status
              return (
              <button
                className={selectedGroup?.team_id === group.team_id ? 'team-management-item selected' : 'team-management-item'}
                type="button"
                key={group.team_id}
                aria-current={selectedGroup?.team_id === group.team_id ? 'page' : undefined}
                onClick={() => { setSelectedTeamId(group.team_id); setSelectedVersionKey(versionKey(preferred)) }}
              >
                <span className="team-management-item-top"><strong>{group.name}</strong><Tag color={status === 'PUBLISHED' ? 'green' : status === 'DRAFT' ? 'gold' : 'default'}>{draftsCount > 1 ? `${draftsCount} 个草稿` : versionStatusLabel(status)}</Tag></span>
                <span className="team-management-item-meta">{group.versions.length} 个版本 · 最近 v{preferred.version} · {preferred.members?.length ?? 0} 名成员</span>
              </button>
              )
            })}
            {!filteredTeamGroups.length && <Empty className="team-management-search-empty" image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的团队" />}
            </div>
          </nav>

          <main className="team-management-detail" aria-label="团队版本配置">
            {detailQuery.isError ? <Alert type="error" showIcon message="团队版本读取失败" action={<Button aria-label="重试读取团队版本" onClick={() => void detailQuery.refetch()}>重试</Button>} /> : detailQuery.isLoading ? <div className="team-management-loading"><Spin /><Text>正在读取版本详情…</Text></div> : team ? (
              <TeamConfigurationEditor
                team={team}
                teamVersions={selectedGroup?.versions ?? []}
                fakeUser={fakeUser}
                canManage={canManage}
                onChanged={refreshTeam}
                onSelectVersion={(next) => { setSelectedTeamId(next.team_id); setSelectedVersionKey(versionKey(next)) }}
              />
            ) : <Empty description="选择一个团队版本查看详情。" />}
          </main>
        </div>
      )}

      <Modal
        title="新建团队草稿"
        open={createOpen}
        onCancel={() => { setCreateOpen(false); setNewTeamName('') }}
        onOk={() => createMutation.mutate(newTeamName.trim())}
        okText="创建草稿"
        cancelText="取消"
        okButtonProps={{ disabled: !newTeamName.trim(), loading: createMutation.isPending }}
        destroyOnHidden
      >
        <label className="team-config-field" htmlFor="new-team-name">团队名称</label>
        <Input id="new-team-name" maxLength={128} value={newTeamName} onChange={(event) => setNewTeamName(event.target.value)} placeholder="例如：数据分析与报告团队" onPressEnter={() => newTeamName.trim() && createMutation.mutate(newTeamName.trim())} />
        <Paragraph type="secondary" className="team-management-modal-note">创建后会进入草稿详情；至少添加 Router、Finalizer 和一名执行成员，再校验发布。</Paragraph>
      </Modal>
    </section>
  )
}
