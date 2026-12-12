import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Empty, Input, Modal, Space, Spin, Tag, Typography, message } from 'antd'

import { createTeam, getTeam, listTeams } from '../../api/client'
import type { TeamVersionSummary } from '../../api/client'
import { useTenantContext } from '../management/TenantContext'
import { TeamConfigurationEditor } from './TeamConfigurationEditor'

const { Paragraph, Text, Title } = Typography

function versionKey(team: TeamVersionSummary): string {
  return `${team.team_id}:${team.version}`
}

/** 租户团队目录与 TeamVersion 配置入口；运行中的对话仍固定原版本。 */
export function TeamManagementPage() {
  const { fakeUser, currentIdentity } = useTenantContext()
  const queryClient = useQueryClient()
  const [selectedTeamKey, setSelectedTeamKey] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [newTeamName, setNewTeamName] = useState('')

  const teamsQuery = useQuery({
    queryKey: ['team-management-list', fakeUser],
    queryFn: () => listTeams(fakeUser),
    refetchInterval: 10000,
  })
  const teams = teamsQuery.data?.items ?? []
  const selectedTeam = useMemo(() => {
    const selected = teams.find((team) => versionKey(team) === selectedTeamKey)
    return selected ?? teams.find((team) => team.status === 'DRAFT') ?? teams[0] ?? null
  }, [selectedTeamKey, teams])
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
      setSelectedTeamKey(`${created.team_id}:${created.version}`)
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
      <Text className="eyebrow">管理 / 团队版本</Text>
      <div className="team-management-heading">
        <div>
          <Title level={2}>团队管理</Title>
          <Paragraph>配置团队成员与运行策略。发布后形成不可变 TeamVersion，新的团队对话才会使用新版本。</Paragraph>
        </div>
        {canManage && <Button type="primary" onClick={() => setCreateOpen(true)}>新建团队</Button>}
      </div>

      {teamsQuery.isError && <Alert type="error" showIcon message="团队列表读取失败" description="团队配置没有发生变化，请重试。" action={<Button onClick={() => void teamsQuery.refetch()}>重试</Button>} />}
      {teamsQuery.isLoading ? <div className="team-management-loading"><Spin /><Text>正在读取团队与版本…</Text></div> : !teams.length ? (
        <Card className="team-management-empty"><Empty description={canManage ? '当前租户还没有团队。创建团队草稿后，可添加员工 Deployment 并配置 Router、Finalizer。' : '当前租户还没有可查看的团队。'}>{canManage && <Button type="primary" onClick={() => setCreateOpen(true)}>创建第一个团队</Button>}</Empty></Card>
      ) : (
        <div className="team-management-layout">
          <nav className="team-management-list" aria-label="租户团队列表">
            <div className="team-management-list-head"><div><Text type="secondary">当前租户</Text><strong>团队与版本</strong></div><Tag>{teams.length} 个版本</Tag></div>
            {teams.map((item) => (
              <button
                className={selectedTeam && versionKey(selectedTeam) === versionKey(item) ? 'team-management-item selected' : 'team-management-item'}
                type="button"
                key={versionKey(item)}
                aria-current={selectedTeam && versionKey(selectedTeam) === versionKey(item) ? 'page' : undefined}
                onClick={() => setSelectedTeamKey(versionKey(item))}
              >
                <span className="team-management-item-top"><strong>{item.name}</strong><Tag color={item.status === 'PUBLISHED' ? 'green' : item.status === 'DRAFT' ? 'gold' : 'default'}>{item.status === 'PUBLISHED' ? '已发布' : item.status === 'DRAFT' ? '草稿' : '已归档'}</Tag></span>
                <span className="team-management-item-meta">v{item.version} · {item.members?.length ?? 0} 名成员</span>
                <span className="team-management-item-meta">Router：{item.router_member_id ?? '未指定'} · Finalizer：{item.finalizer_member_id ?? '未指定'}</span>
              </button>
            ))}
          </nav>

          <main className="team-management-detail" aria-label="团队版本配置">
            {detailQuery.isError ? <Alert type="error" showIcon message="团队版本读取失败" action={<Button onClick={() => void detailQuery.refetch()}>重试</Button>} /> : detailQuery.isLoading ? <div className="team-management-loading"><Spin /><Text>正在读取版本详情…</Text></div> : team ? (
              <TeamConfigurationEditor
                team={team}
                fakeUser={fakeUser}
                canManage={canManage}
                onChanged={refreshTeam}
                onSelectVersion={(next) => setSelectedTeamKey(versionKey(next))}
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
