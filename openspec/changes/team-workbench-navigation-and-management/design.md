# Design

## Context

动机和范围见 `proposal.md`，行为契约见 `specs/conversations-and-channels/spec.md` 与 `specs/agent-team-orchestration/spec.md`。当前 `ManagementLayout` 的主导航有“数字员工”和“运行工作台”；`ConversationWorkbenchPage` 在运行工作台内部用模式切换承载单员工与团队对话。`TeamWorkbench` 已提供 Team/TeamVersion 切换、Router 计划确认、Task/Activity/Worker Pool/Artifact/Delivery，并在页头放了新建团队和团队配置对话框。团队 API 与权限已存在，TeamVersion 发布后不可变。

## Goals / Non-Goals

**Goals:**

- 让运行总览、数字员工对话、团队协作成为同级入口。
- 把团队配置移入独立团队管理页面，复用既有 Team API 和不可变版本模型。
- 在团队协作工作台保留运营任务所需的团队选择、Conversation、计划、任务、活动和产物体验。
- 让管理员/成员在导航、团队列表、编辑与发布操作上的权限反馈一致。

**Non-Goals:**

- 不改 Conversation、OrchestrationRun、Task、Artifact、Delivery 数据模型和 API。
- 不在本 Change 实现 Git 仓库、worktree、代码 diff、提交或 PR。
- 不改变 Router 计划、Task 调度、Worker Pool、审批和 ArtifactDelivery 语义。
- 不重做数字员工管理、资源中心、模型管理和部署管理页面。

## Decisions

### 1. 主导航将运行入口与管理入口分区

运行区按以下顺序展示：`运行工作台`、`数字员工对话`、`团队协作`。管理区展示：`数字员工管理`、`团队管理`、`资源中心`、`模型管理`、`部署记录`。将原“数字员工”改名为“数字员工管理”，避免与单员工对话入口混淆。

```mermaid
flowchart TB
    Shell[管理台]
    Shell --> Run[运行工作台：运行概览/待处理]
    Shell --> Single[数字员工对话：SINGLE_AGENT]
    Shell --> Team[团队协作：TEAM]
    Shell --> EmpAdmin[数字员工管理]
    Shell --> TeamAdmin[团队管理：Team/TeamVersion 配置]
    Shell --> Resources[资源中心]
    Shell --> Models[模型管理]
    Shell --> Deployments[部署记录]
    TeamAdmin -->|发布不可变 TeamVersion| Team
    Team -->|只选择已发布版本| Team
```

`运行工作台`作为轻量入口页，说明单员工对话与团队协作的适用场景并链接到各自页面；不显示最近 Run、待处理或任务聚合，因为当前没有跨单聊与团队的统一查询 API，本期也不新增该 API。数字员工对话和团队协作各自使用现有工作台主体。

### 2. 单聊与团队协作使用独立路由并兼容旧入口

路由建议：

| 页面 | 路由 | 组件/来源 |
|---|---|---|
| 运行工作台 | `/enterprise/workbench` | 轻量运行方式入口页，不依赖新增后端聚合查询 |
| 数字员工对话 | `/enterprise/employee-chat` | 复用 `ConversationWorkbench` 单员工模式 |
| 团队协作 | `/enterprise/team-collaboration` | 复用 `TeamWorkbench` |
| 团队管理 | `/enterprise/teams` | 新增团队列表和配置页 |

历史 `/workspace/chat` 与旧工作台入口需兼容重定向；若旧链接携带会话标识，重定向应根据已知 Conversation mode 选择目标页面，不重建 Conversation、不改变 Session/Run。当前没有可证明模式的旧链接应落到运行总览或明确的模式选择入口，不猜测绑定关系。

### 3. 团队管理集中负责团队配置

团队管理采用“团队列表 + 版本详情/配置”布局。列表显示名称、草稿/已发布状态、当前版本、成员数量、Router/Finalizer 摘要和更新时间。选中团队后可查看版本历史与配置。新建或编辑草稿时复用现有表单字段：团队模式、审批策略、最大并发、交付策略、Router、Finalizer、成员 Deployment、成员角色、Harness/EngineProvider、ModelRoute/默认模型/能力快照和成员并发。

已发布版本只读；编辑从现有发布版本派生新草稿，重新校验后再发布新版本。团队管理不复制运行状态面板。团队协作页保留已发布 TeamVersion 选择器和“管理团队”链接，移除新建/编辑/发布配置弹窗；计划确认、重试、暂停/恢复、取消和交付操作留在团队协作页。

### 4. 复用现有 API 与权限，不新增控制面数据

团队管理页面复用 `listTeams`、`getTeam`、`createTeam`、`updateTeamRoles`、`addTeamMember`、`removeTeamMember`、`updateTeamPolicy`、`publishTeam` 及 Deployment/EngineProvider/ModelRoute 查询。成员 `engine_name` 映射到 EngineProvider 显示名；成员 `model_route_id` 关联 ModelRoute 的 alias、provider 与 `profile.model_name`；结合 Deployment runtime config/effective route 摘要标明使用的配置来源。界面明确配置入口：Harness/EngineProvider 在“部署记录 → Deployment 运行配置”维护；ModelRoute 在 Deployment 运行配置中覆盖，未覆盖时来自创建团队对话身份解析出的用户/租户/平台有效默认值，并可在“模型管理 → ModelRoute”查看维护。缺失路由时显示明确未配置态并链接到相应运行配置入口。团队成员行展示解析结果只读；修改来源配置后，管理员需在团队草稿中重新添加该成员并发布新 TeamVersion，不能静默改写现有版本或 Conversation。团队协作复用现有 Conversation、Activity、Task、Event、Artifact 和 Delivery API。

`can_manage` 控制团队创建、草稿配置、发布和成员变更；`can_operate` 控制创建 Conversation、确认计划、任务操作和交付；只读成员仍可查看其授权的团队活动。前端隐藏无权按钮，后端现有鉴权继续作为最终边界。API 错误以现有错误类别展示；读取失败显示重试，配置冲突保留表单并提示刷新，发布依赖错误显示缺失项。

### 5. TeamVersion 绑定继续保持固定

```mermaid
sequenceDiagram
    participant A as 团队管理员
    participant M as 团队管理
    participant API as Team API
    participant W as 团队协作
    participant DB as TeamVersion/Conversation
    A->>M: 创建或编辑草稿
    M->>API: 保存成员与团队策略
    API->>DB: 校验租户与修订并保存草稿
    A->>M: 发布
    M->>API: publishTeam
    API->>DB: 生成不可变 TeamVersion
    W->>API: 查询可用已发布 TeamVersion
    W->>API: 用选定版本创建 TEAM Conversation
    API->>DB: 固定版本、成员和策略快照
```

### 6. 用户可提交自己的方案；长计划独立展开

团队输入区提供 `ROUTER_PROPOSE`（默认）和 `USER_PLAN_EXECUTE` 两种提交意图。前者沿用 TeamVersion 的审批策略；后者表示用户提交本身就是对该方案的直接执行授权。Router 仍将用户正文转换为任务 DAG，但必须保持目标/步骤意图，不擅自扩展范围；服务端校验团队成员、能力、DAG、租户和预算后，才允许自动启动 READY 节点。直接执行意图只越过“计划二次确认”，不越过成员/租户/能力校验、工具策略或单项高风险动作审批。

```mermaid
flowchart LR
    Input[提交需求/方案 + plan_intent]
    Input --> Router[固定 Router Worker]
    Router --> Parse[结构化 DAG]
    Parse --> Validate{成员/能力/DAG/租户校验}
    Validate -->|失败| Block[PLAN_INVALID / BLOCKED，无 TaskAttempt]
    Validate -->|ROUTER_PROPOSE + CONFIRM| Confirm[AWAITING_PLAN_APPROVAL]
    Confirm -->|用户确认| Start[Scheduler 启动 READY]
    Validate -->|USER_PLAN_EXECUTE| Audit[记录用户直接执行意图]
    Audit --> Start
```

Team turn API 扩展可选 `plan_intent` 字段，允许值为 `ROUTER_PROPOSE` 与 `USER_PLAN_EXECUTE`，缺省兼容旧客户端。幂等请求摘要必须包含 Conversation、固定 TeamVersion、正文和 `plan_intent`；同 key 改变正文或意图返回 `IDEMPOTENCY_CONFLICT`。队列路径仍由受信 Worker 持有凭据并执行，API 不直接运行模型。事件/审计保存用户、Conversation、plan_intent、router_run_id、plan_revision 和校验/自动启动结果，不保存额外秘密。

Router 计划在群聊时间线只呈现可读摘要和关键状态；“查看完整计划”打开独立 dialog/drawer，正文区域限制高度并滚动，任务 DAG、依赖、成员/能力、验收条件在完整视图中展示。面板标题和关闭/确认操作保持可见，窄屏下全屏或近全屏展开，Esc 和键盘焦点管理正常。用户自己提交的长方案也按摘要折叠，保留可回看的原文。

团队协作主工作区锁定在视口可用高度内：左栏 Conversation 列表、中心消息时间线、右侧任务/成员/产物各自使用 `min-height: 0` 和独立 `overflow`，中心输入框保持在时间线底部；长时间线不得增加页面总高度。窄屏下三栏改为纵向卡片，每块设置最大高度并分别滚动，页面可纵向浏览卡片，不出现横向溢出。

### 数据模型、API 与状态

- 不新增或修改 MySQL 表；继续使用 Team 草稿、不可变 TeamVersion、TeamMember、ConversationTeamBinding、OrchestrationRun、Task、Artifact 和 Delivery。
- 团队管理沿用现有 Team CRUD/发布 API；团队 turn API 增加可选 `plan_intent` 字段，旧客户端省略时行为不变。持久层无需新增业务表；若实现时需要持久化新的直接执行意图审计字段，优先使用现有 Orchestration/Event 记录。
- 团队管理状态：`DRAFT` 可编辑/发布；`PUBLISHED` 只读并可用于新 Conversation；历史版本只读；无团队/无权限/加载/失败均有独立状态。
- Conversation 状态和团队 Run 状态保持现有语义，不因路由拆分而重置。
- `ROUTER_PROPOSE` 可进入 `AWAITING_PLAN_APPROVAL`；`USER_PLAN_EXECUTE` 在验证失败前不创建可执行 TaskAttempt，验证成功后进入 `READY/RUNNING`。运行中出现工具级审批时保持既有 `WAITING_APPROVAL`。

### 权限、凭据、错误、审计与幂等

- 所有列表和详情仍使用当前认证 platform/tenant/user；不得从 URL 或前端团队 ID 推断租户授权。
- `USER_PLAN_EXECUTE` 只能由有 `can_operate` 权限的 Conversation 参与者发起，且幂等重放必须匹配相同正文与意图。
- 配置页不读取或展示 Secret 明文；只展示 EngineProvider/ModelRoute 的安全摘要。
- 保存/发布仍沿用现有 TeamVersion 修订冲突、依赖校验和审计；Conversation 创建、任务计划确认及 Artifact Delivery 继续使用现有幂等键和后端权限。
- 用户方案被理解为对执行计划的显式确认，仍须经 Router/服务端完整校验；高风险 Tool Approval 是独立边界，不因 `USER_PLAN_EXECUTE` 跳过。
- 页面切换失败不清除服务器端 Conversation/Run；团队版本切换时提示会创建绑定新版本的新 Conversation，不改变已有对话。

### 原型与实现映射

- 运行工作台入口：`docs/原型/运行工作台.html`。映射到 `ManagementLayout` 与 `App.tsx`，只链接到单员工对话和团队协作，不展示未实现的统一 Run 汇总。
- 团队协作与全局导航：`docs/原型/团队协作工作台.html`。映射到 `ManagementLayout`、`App.tsx`、`ConversationWorkbenchPage.tsx` 与 `TeamWorkbench.tsx`，包含同级导航、通用团队对话、计划确认、任务/活动/产物和权限状态。
- 团队协作原型还覆盖两种提交意图和长计划可滚动详情；长方案不得把主时间线挤成长页面。
- 团队配置管理：`docs/原型/团队管理.html`。映射到新 `TeamManagementPage` 与现有 Team 配置 API/表单，覆盖列表、草稿、版本详情、成员配置、权限只读、加载/空/错误和发布成功。
- 两个 HTML 都使用演示数据，不连接服务或暴露凭据，沿用当前浅色管理台色板/字体/圆角/间距和响应式断点。

### 迁移与回滚

1. 先注册新路由与导航项，保持旧路径转发。
2. 提取团队配置表单与数据加载逻辑到团队管理页，再从团队运行页移除管理操作。
3. `/enterprise/workbench` 切换为运行总览；单聊/团队路由复用既有组件。
4. 回滚时恢复旧的模式切换入口和团队配置对话框；保留新路由兼容重定向。没有数据库迁移，回滚不影响已存 TeamVersion/Conversation。

### 可观测性

- 页面复用既有 API request_id、Team/Conversation/Orchestration 标识和错误提示；不记录提示正文、SecretRef 或凭据。
- 版本发布、配置保存、计划确认和产物交付继续通过现有审计与服务端事件观察。

### 已验证项与未验证项

- 已验证（只读代码检查）：当前侧栏由 `ManagementLayout` 定义；单聊/团队模式共用 `ConversationWorkbenchPage` 容器；`TeamWorkbench` 已包含团队选择、配置弹窗、发布、任务、活动和产物 API 调用。
- 未验证：路由拆分后的 React 行为、旧深链接兼容、团队管理页在只读/无团队/错误状态下的交互、`USER_PLAN_EXECUTE` 的队列/幂等/自动启动链路、超长计划在真实数据下的可读性，以及端到端导航与版本固定体验。

### 验证命令

```bash
cd frontend && npm test
cd frontend && npm run build
python -m pytest backend/tests/test_team_api.py backend/tests/test_conversations.py -q
python - <<'PY'
from html.parser import HTMLParser
from pathlib import Path
for path in [Path('docs/原型/运行工作台.html'), Path('docs/原型/团队协作工作台.html'), Path('docs/原型/团队管理.html')]:
    HTMLParser().feed(path.read_text(encoding='utf-8'))
    print(f'HTML parser: OK: {path}')
PY
python - <<'PY'
from pathlib import Path
import re
for name in ('运行工作台', '团队协作工作台', '团队管理'):
    html = Path(f'docs/原型/{name}.html').read_text(encoding='utf-8')
    scripts = re.findall(r'<script>(.*?)</script>', html, re.S)
    Path(f'/tmp/{name}.js').write_text('\n'.join(scripts), encoding='utf-8')
PY
node --check /tmp/团队协作工作台.js
node --check /tmp/团队管理.js
node --check /tmp/运行工作台.js
git diff --check
```
