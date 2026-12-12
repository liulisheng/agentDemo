import { useTenantContext } from '../management/TenantContext'
import { TeamWorkbench } from './TeamWorkbench'

/** 独立的 TEAM Conversation 运行页面，沿用现有团队编排工作台。 */
export function TeamCollaborationPage() {
  const { fakeUser } = useTenantContext()
  return <TeamWorkbench fakeUser={fakeUser} />
}
