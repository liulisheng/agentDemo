import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'

import { App } from './App'

beforeEach(() => {
  window.localStorage.clear()
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true,
    json: async () => ({ items: [] }),
  })))
})

function renderApp(path: string) {
  window.history.replaceState({}, '', path)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>,
  )
}

test('application root opens the digital employee management console', async () => {
  renderApp('/')

  expect(await screen.findByRole('region', { name: '数字员工目录' })).toBeInTheDocument()
  const managementNav = screen.getByRole('navigation', { name: '管理导航' })
  expect(within(managementNav).getByRole('link', { name: '资源中心' })).toHaveAttribute('href', '/enterprise/resources')
})

test('legacy open gallery route redirects to Resource Center', async () => {
  renderApp('/workspace/gallery')

  expect(await screen.findByRole('region', { name: '资源中心' })).toBeInTheDocument()
  expect(screen.queryByText('开放广场平台')).not.toBeInTheDocument()
})

test('digital employee conversation is a standalone sibling entry', () => {
  renderApp('/enterprise/employee-chat')

  expect(screen.getByRole('navigation', { name: '对话列表' })).toBeInTheDocument()
  expect(screen.getByRole('main', { name: '对话与运行时间线' })).toBeInTheDocument()
  expect(screen.getByRole('complementary', { name: 'Run 快照与会话文件' })).toBeInTheDocument()
})

test('runtime workbench is a lightweight launcher for both conversation modes', () => {
  renderApp('/enterprise/workbench')

  expect(screen.getByRole('heading', { name: '运行工作台' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '打开数字员工对话' })).toHaveAttribute('href', '/enterprise/employee-chat')
  expect(screen.getByRole('link', { name: '打开团队协作' })).toHaveAttribute('href', '/enterprise/team-collaboration')
  expect(within(screen.getByRole('navigation', { name: '管理导航' })).getByRole('link', { name: '团队管理' })).toHaveAttribute('href', '/enterprise/teams')
})

test('legacy chat route redirects to standalone single-agent conversation', () => {
  renderApp('/workspace/chat')

  expect(screen.getByRole('navigation', { name: '对话列表' })).toBeInTheDocument()
  expect(screen.getByRole('main', { name: '对话与运行时间线' })).toBeInTheDocument()
})

test('legacy runtime defaults redirect to the standalone platform configuration page', async () => {
  renderApp('/enterprise/models?tab=runtime-defaults')
  expect(await screen.findByRole('heading', { name: '运行环境' })).toBeInTheDocument()
  expect(window.location.pathname).toBe('/enterprise/runtime-environment')
  expect(within(screen.getByRole('navigation', { name: '平台配置导航' })).getByRole('link', { name: '运行环境' })).toHaveAttribute('aria-current', 'page')
})

test('team collaboration and team management routes are reachable', async () => {
  const { unmount } = renderApp('/enterprise/team-collaboration')
  expect(await screen.findByRole('region', { name: '团队协作工作台' })).toBeInTheDocument()

  unmount()
  renderApp('/enterprise/teams')
  expect(await screen.findByRole('heading', { name: '团队管理' })).toBeInTheDocument()
})

test('unknown routes return to the employee directory', async () => {
  renderApp('/enterprise/unknown-route')
  expect(await screen.findByRole('region', { name: '数字员工目录' })).toBeInTheDocument()
})
