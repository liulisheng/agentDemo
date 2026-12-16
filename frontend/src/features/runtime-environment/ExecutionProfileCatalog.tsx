import { Button, Input, Pagination, Tag, Typography } from 'antd'
import { useMemo, useState } from 'react'

import type { ExecutionProfileSummary } from '../../api/client'

interface ExecutionProfileCatalogProps {
  profiles: ExecutionProfileSummary[]
  latestById: Map<string, ExecutionProfileSummary>
  canManage: boolean
  busy: boolean
  onEdit: (profile: ExecutionProfileSummary) => void
  onFork: (profile: ExecutionProfileSummary) => void
  onPublish: (profile: ExecutionProfileSummary) => void
}

function VersionStatus({ profile }: { profile: ExecutionProfileSummary }) {
  return <span className="profile-version-status">
    <Tag color={profile.status === 'PUBLISHED' ? 'success' : 'gold'}>{profile.status === 'PUBLISHED' ? '已发布' : '草稿'}</Tag>
    {profile.engine_execution_mode === 'SIMULATION' && <Tag color="blue">演示</Tag>}
    {!profile.engine_available && <Tag color="error">引擎未启用</Tag>}
    {profile.runtime_policy_supported === false && <Tag color="warning">环境策略待接入</Tag>}
  </span>
}

function policyDescription(profile: ExecutionProfileSummary) {
  return [
    profile.workspace_profile_id && `Workspace ${profile.workspace_profile_id}`,
    profile.sandbox_profile_id && `Sandbox ${profile.sandbox_profile_id}`,
    profile.approval_policy && profile.approval_policy !== 'none' && `审批 ${profile.approval_policy}`,
  ].filter(Boolean).join(' · ')
}

/** 按方案归并版本，避免历史记录挤占最新版本的操作空间。 */
export function ExecutionProfileCatalog({ profiles, latestById, canManage, busy, onEdit, onFork, onPublish }: ExecutionProfileCatalogProps) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const groups = useMemo(() => {
    const byId = new Map<string, ExecutionProfileSummary[]>()
    profiles.forEach((profile) => byId.set(profile.id, [...(byId.get(profile.id) ?? []), profile]))
    return [...byId.entries()].map(([id, versions]) => ({
      id, versions: versions.sort((a, b) => (b.version ?? 0) - (a.version ?? 0)),
    })).sort((a, b) => a.id.localeCompare(b.id))
  }, [profiles])
  const term = search.trim().toLowerCase()
  const filtered = groups.filter(({ id, versions }) =>
    `${id} ${versions.map((item) => `${item.engine_name} v${item.version}`).join(' ')}`.toLowerCase().includes(term))
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length / 8)))

  return <div className="execution-profile-list">
    <div className="profile-list-toolbar">
      <Input type="search" aria-label="搜索执行方案" placeholder="搜索引擎或方案 ID" allowClear value={search}
        onChange={(event) => { setSearch(event.target.value); setPage(1) }} />
      <Typography.Text type="secondary">{filtered.length} 个方案</Typography.Text>
    </div>
    {filtered.length === 0 ? <Typography.Text type="secondary" role="status">没有匹配的方案，请调整搜索条件。</Typography.Text> : (
      <ul className="profile-group-list">
        {filtered.slice((currentPage - 1) * 8, currentPage * 8).map(({ id, versions }) => {
          const latest = versions[0]
          const canAct = canManage && latestById.get(id)?.version === latest.version
          return <li className="profile-group" key={id}>
            <div className="profile-group-main">
              <div className="profile-group-info">
                <div className="profile-group-heading"><strong>{latest.engine_name}</strong><span className="profile-version-number">v{latest.version ?? '—'}</span><VersionStatus profile={latest} /></div>
                <code title={id}>{id}</code>
                {policyDescription(latest) && <small>环境策略：{policyDescription(latest)}</small>}
              </div>
              {canAct && <div className="profile-group-actions">
                {latest.status === 'PUBLISHED' ? <Button type="link" loading={busy} onClick={() => onFork(latest)}>创建新版本</Button> : <>
                  <Button type="link" onClick={() => onEdit(latest)}>编辑草稿</Button>
                  <Button type="link" loading={busy} onClick={() => onPublish(latest)}>发布</Button>
                </>}
              </div>}
            </div>
            {versions.length > 1 && <details className="profile-version-history">
              <summary>历史版本（{versions.length - 1}）</summary>
              {versions.slice(1).map((item) => <div className="profile-history-row" key={item.version}>
                <span>{item.engine_name} · v{item.version ?? '—'}</span><VersionStatus profile={item} />
                {policyDescription(item) && <small>环境策略：{policyDescription(item)}</small>}
              </div>)}
            </details>}
          </li>
        })}
      </ul>
    )}
    {filtered.length > 8 && <Pagination current={currentPage} pageSize={8} total={filtered.length} showSizeChanger={false} onChange={setPage} />}
  </div>
}
