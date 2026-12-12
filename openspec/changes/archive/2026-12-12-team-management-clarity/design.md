# Design

## Context

参见 `proposal.md - Why` 和 `specs/agent-team-orchestration/spec.md`。现有 `TeamManagementPage` 从 `listTeams` 收到版本列表，将版本逐项渲染为团队目录条目；`TeamConfigurationEditor` 又在同一详情流中依次显示策略、成员运行配置、成员添加和发布操作。已有 Team API、TenantContext、权限字段和 TeamVersion 生命周期可直接复用，不涉及持久化变化。

## Goals / Non-Goals

**Goals:**

- 以 `team_id` 聚合目录条目，切换团队后在详情头部选择该团队的精确版本。
- 把成员与运行环境、团队策略、版本历史拆为清晰的详情分区，默认先显示最常用的成员配置。
- 让当前租户、团队、版本状态和可执行的下一步始终可见。
- 在草稿状态提供明确的策略重置/保存/校验发布操作区；其他状态保留只读呈现。
- 更新 React 页面、组件测试、中文说明和独立静态原型，并沿用当前管理台的设计基线。

**Non-Goals:**

- 不改变 Team/TeamVersion、成员、Harness、ModelRoute、审批和交付数据模型。
- 不新增后端 API、数据库迁移、权限类型或运行工作台入口。
- 不改写团队成员逐个编辑能力；仅重排已有编辑表单和操作。

## Decisions

### 视觉与布局方向

- **色板**：画布 `#edf3f1`、内容底 `#ffffff`、正文 `#183330`、次级文字 `#647672`、分隔线 `#d6e2de`、主操作松石绿 `#21645a`。不引入新的色彩语义。
- **字体**：沿用 `Inter` 与系统中文字体栈（PingFang SC / Microsoft YaHei）；标题、正文、注释保持现有字号层级。
- **布局**：桌面采用左侧团队目录、右侧版本详情的主从布局；右侧顶部固定团队/版本上下文，内容区用“成员与运行配置 / 团队策略 / 版本历史”三个分区入口，一次只展示一个分区。添加成员使用显式入口和模态表单，不在成员表下方常驻展开表单；草稿操作区吸附在详情底部。窄屏将目录改为顶部团队选择器，分区入口允许横向滚动，字段改为单列。
- **结构草图**：

  ```text
  ┌ 团队目录 ────────────┬ 选中团队 / 版本选择 / 状态 / 创建草稿 ───────────┐
  │ 搜索团队             │ 成员与运行配置 | 团队策略 | 版本历史            │
  │ 团队 A  · 有草稿      │                                                 │
  │ 团队 B  · 已发布      │ 当前分区内容                                  │
  │                      │                                                 │
  └ 当前租户             ┴ 草稿：重置未保存策略 / 保存 / 校验并发布          ┘
  ```

- **原则**：用信息分区表达不可变版本边界，不用重复卡片、标签和说明文字装饰。目录只回答“哪个团队/有哪些版本”，详情只回答“当前版本是什么/现在能做什么”。

### 页面和状态流

```mermaid
flowchart LR
  Directory[租户团队目录\n按 team_id 聚合] -->|选择团队| Header[团队与版本上下文]
  Header -->|选择精确版本| Detail[成员 / 策略 / 版本历史]
  Detail -->|已发布 + can_manage| Fork[创建新草稿]
  Detail -->|DRAFT + can_manage| Edit[编辑现有配置]
  Edit --> Reset[重置未保存策略改动]
  Edit --> Save[保存团队配置]
  Edit --> Publish[校验并发布]
  Publish -->|成功| Published[新 TeamVersion 只读]
  Detail -->|无 can_manage| Readonly[只读快照]
```

### 页面组件与数据来源

```mermaid
flowchart TB
  Tenant[当前 TenantContext] --> Page[TeamManagementPage]
  Page --> List[listTeams]
  List --> Group[按 team_id 聚合版本]
  Page --> Header[团队/版本选择器]
  Header --> Detail[getTeam(team_id, version)]
  Detail --> Sections[成员 / 策略 / 版本历史]
  Sections --> Editor[TeamConfigurationEditor]
  Editor --> ExistingAPI[既有 Team、Deployment、EngineProvider、ModelRoute API]
  Editor --> Permission[can_manage + TeamVersion.status]
```

替代方案：保留所有字段同时纵向展开会继续产生长页面；为策略和版本历史新开独立路由会丢失选中团队上下文并增加导航往返。因此本设计采用单页主从布局和详情内分区。

### 数据模型与 API/状态

- 不新增表或字段。目录分组仅在前端对 `listTeams` 返回的 TeamVersion 摘要按 `team_id` 分组；选择器显示该团队可访问的版本，不丢弃 DRAFT、PUBLISHED 或历史版本。
- 详情继续由 `getTeam(team_id, version)` 读取，严格以用户选择的 `team_id + version` 查询，不自动把已选历史版本替换为最新版本。
- 草稿新增团队仍使用 `createTeam`；从已发布版本创建下一个草稿仍使用 `forkTeamRevision`；成员添加/移除沿用即时写入 API，策略字段保持本地编辑态并由保存操作提交，发布继续调用现有 API。
- 状态语义保持 `DRAFT` 可编辑、`PUBLISHED` 不可原地修改、历史/归档版本只读。新 Conversation 仍由团队协作页绑定已发布 TeamVersion。
- API 错误和并发修订冲突通过既有错误处理显示在当前详情中，保留选择的团队/版本，不清除输入状态。

### 租户、角色与凭据边界

- TenantContext 当前租户标签持续显示；团队分组只使用当前认证上下文 `listTeams` 返回的数据，不接受 URL 或前端构造的 tenant id 作为授权来源。
- `can_manage` 与版本状态共同决定编辑控件；前端隐藏操作只改善可读性，服务端授权仍是最终边界。
- ModelRoute、EngineProvider、模型名称和配置来源按当前只读摘要展示，不展示 Secret/SecretRef 明文。

### 加载、空、错误和发布状态

- 团队列表加载时保留页面骨架；没有团队时，管理员看到创建入口，普通成员看到只读说明。
- 团队列表或详情失败时保留租户及可保留的选择上下文，展示局部错误和重试入口。
- 未解析到团队或版本时提供“选择团队/版本”提示，不渲染空白配置表单。
- 草稿发布按钮仍由 Router/Finalizer 与现有服务端校验控制；失败保留编辑上下文并显示稳定错误文字。

### 可观测性、迁移与回滚

- 无新增服务端事件、审计事件、数据库迁移或运行依赖；已有 API 日志和审计行为不变。
- 部署只更新前端静态资源。回滚时恢复原 `TeamManagementPage`/`TeamConfigurationEditor` 与 CSS；TeamVersion 数据和 Team API 兼容不受影响。
- 页面切换分区不发起写请求；成员增删会立即调用既有接口，策略字段只有保存/发布操作会提交，发布按钮只调用既有版本发布流程。

## Risks / Trade-offs

- [团队版本目录分组误隐藏历史草稿或发布版本] → 根据 `team_id` 保留每个 `version`，在详情选择器中显式展示状态与版本号；测试同一团队含 DRAFT/PUBLISHED 多版本。
- [固定操作区遮挡窄屏内容] → 桌面仅在详情列内吸附；窄屏恢复文档流并检查窄视口交互。
- [分区切换让用户误以为字段消失] → 详情头部持续呈现版本、状态和分区导航，并为每个分区提供清楚标题。
- [用户将策略重置理解为删除整个草稿] → 操作明确命名为“重置未保存策略改动”，并说明成员增删已立即写入草稿，不提供不存在的取消草稿 API。

## 验证计划

- 组件测试：同团队版本聚合和切换、草稿编辑/发布、已发布只读、普通成员只读、空/加载/错误重试、并发冲突保留上下文。
- `cd frontend && npm test -- TeamManagementPage.test.tsx App.test.tsx`。
- `cd frontend && npm run build`。
- 对 `docs/原型/团队管理界面梳理.html` 运行 HTML parser、内联脚本 `node --check` 和 `git diff --check`；浏览器检查桌面/窄屏布局、键盘可达焦点、草稿与只读模式。

已验证：现有 React 管理页、TeamConfigurationEditor、组件测试和 `docs/原型/团队管理.html` 已只读检查；现有 API 提供目录、详情、版本分叉、成员、策略、保存和发布操作。

已验证：React 分区测试、团队管理组件测试、键盘分区切换测试、全量前端测试与生产构建均通过；原型经 HTMLParser、内联脚本语法和差异检查；用户目视确认 1440px 桌面与 390px 窄屏的团队管理布局清楚。

未验证：本次没有获取自动化浏览器截图；真实生产租户数据规模下的长目录滚动仍需上线后观察。
