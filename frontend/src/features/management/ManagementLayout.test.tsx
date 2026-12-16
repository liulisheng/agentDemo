import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { expect, test } from 'vitest'

import { ManagementLayout, ManagementPlaceholder } from './ManagementLayout'
import { TenantProvider, useTenantContext } from './TenantContext'

function TenantName() {
  const { currentIdentity } = useTenantContext()
  return <span>{currentIdentity.tenantName} / {currentIdentity.roleName}</span>
}

test('management shell separates runtime entries from management destinations', async () => {
  window.localStorage.clear()
  render(
    <MemoryRouter initialEntries={['/enterprise/employees']}>
      <TenantProvider>
        <Routes>
          <Route path="/enterprise" element={<ManagementLayout />}>
            <Route path="employees" element={<ManagementPlaceholder title="员工目录内容" />} />
            <Route path="resources" element={<ManagementPlaceholder title="资源中心内容" />} />
            <Route path="deployments" element={<ManagementPlaceholder title="部署记录内容" />} />
          </Route>
        </Routes>
      </TenantProvider>
    </MemoryRouter>,
  )

  const runtimeNav = screen.getByRole('navigation', { name: '运行导航' })
  const managementNav = screen.getByRole('navigation', { name: '管理导航' })
  const platformNav = screen.getByRole('navigation', { name: '平台配置导航' })
  expect(within(platformNav).getByRole('link', { name: '模型管理' })).toHaveAttribute('href', '/enterprise/models')
  expect(within(platformNav).getByRole('link', { name: '运行环境' })).toHaveAttribute('href', '/enterprise/runtime-environment')
  expect(within(runtimeNav).getByRole('link', { name: '运行工作台' })).toHaveAttribute('href', '/enterprise/workbench')
  expect(within(runtimeNav).getByRole('link', { name: '数字员工对话' })).toHaveAttribute('href', '/enterprise/employee-chat')
  expect(within(runtimeNav).getByRole('link', { name: '我的任务' })).toHaveAttribute('href', '/enterprise/my-tasks')
  expect(within(runtimeNav).getByRole('link', { name: '团队协作' })).toHaveAttribute('href', '/enterprise/team-collaboration')
  expect(within(managementNav).getByRole('link', { name: '数字员工管理' })).toHaveAttribute('href', '/enterprise/employees')
  expect(within(managementNav).getByRole('link', { name: '团队管理' })).toHaveAttribute('href', '/enterprise/teams')
  expect(within(managementNav).getByRole('link', { name: '资源中心' })).toHaveAttribute('href', '/enterprise/resources')
  expect(within(managementNav).getByRole('link', { name: '部署记录' })).toHaveAttribute('href', '/enterprise/deployments')
  expect(screen.queryByRole('link', { name: 'Skill 管理' })).not.toBeInTheDocument()
  expect(screen.getByText('员工目录内容')).toBeInTheDocument()

  fireEvent.change(screen.getByLabelText('当前身份'), { target: { value: 'admin-other' } })
  expect(screen.getByRole('heading', { name: '租户 B' })).toBeInTheDocument()
  expect(screen.getByLabelText('当前身份')).toHaveValue('admin-other')
})
