# Design

## Context

参见 [proposal.md](proposal.md) 和 [spec.md](specs/run-queue/spec.md)。员工工作台当前只显示各 Conversation 的最新 Run；没有跨对话个人队列查询。现有 `POST /api/v1/runs/{run_id}/cancel` 已验证提交者，在事务中把 QUEUED 置为 CANCELLED；若 Worker 已领取则置为 CANCELLING。

Run 持久化在 MySQL `runs` 表，包含 platform、tenant、session、submitter、state、created_at 和编排关联。员工/Session/Conversation binding 可用于构建展示摘要。团队 Router、Orchestration 和 Task 有独立取消 API，不能从个人员工队列直接操作。

员工对话视觉基线为 `ConversationWorkbench`、`ConversationWorkbenchPage` 和 `docs/原型/员工对话文件工作区.html`：浅色管理台、白色面板、松绿、琥珀、砖红状态、8–12px 圆角及 740px 窄屏断点。原型为 `docs/原型/我的排队任务.html`。

## Goals / Non-Goals

**Goals:**

- 用户跨员工 Conversation/Session 查看自己仍为 QUEUED 的 Run，最久等待项优先。
- 列表只返回识别和取消任务所需的摘要，不返回 Prompt、消息正文、结果或 Secret。
- 复用现有取消状态机和提交者权限，处理 Worker claim 竞态。
- 工作台显示计数、分页、加载/空/错误/取消状态。

**Non-Goals:**

- 不列出/取消团队 Router、Orchestration、Task 或成员 Run。
- 不改变调度、优先级、沙箱配额或复用策略。
- 不新增 Run 状态、业务表或内容读取权限。

## Decisions

### 查询 API 和数据模型

新增 `GET /api/v1/runs/queued?limit=20&cursor=<opaque>`，并将静态 `/runs/queued` 注册在 `GET /runs/{run_id}` 之前。查询身份从 `IdentityContext` 读取，不接受请求参数指定 user/tenant。SQL 限定 platform、tenant、`submitted_by_user_id` 和 `state='QUEUED'`，且排除 `orchestration_id/task_id/parent_run_id` 非空的团队 Run；关联 Session、员工目录和 Conversation binding。没有 Conversation binding 的历史 Session Run 仍显示员工和 Session 摘要。

响应 `{items,next_cursor,total}`；每项只包含 `run_id/status/session_id/employee_id/employee_name/conversation_id/conversation_title/created_at`。不序列化 `RunRecord`、完整 Snapshot、Prompt、消息正文、结果引用、路径或 SecretRef。按 `(created_at, run_id)` 升序稳定分页，默认 20、上限 100，cursor 为不透明分页位置，不是授权凭据。Fake/InMemory 和 MySQL Repository 使用同一只读端口契约。

```mermaid
flowchart LR
  U[当前用户] --> UI[员工工作台：我的排队任务]
  UI -->|GET queued| API[Run Queue API]
  API --> AUTH[IdentityContext：platform/tenant/user]
  API --> REPO[ExecutionRepository]
  REPO --> DB[(runs + sessions + 对话摘要)]
  UI -->|POST /runs/{id}/cancel| C[现有取消 API]
  C --> LOCK[事务锁定并校验提交者]
  LOCK --> Q{Run 当前状态}
  Q -->|QUEUED| X[CANCELLED]
  Q -->|STARTING/RUNNING| W[CANCELLING → Worker]
```

```mermaid
sequenceDiagram
  participant U as 用户
  participant UI as Workbench
  participant API as Run API
  participant DB as MySQL
  participant W as Worker
  U->>UI: 打开个人队列
  UI->>API: GET /api/v1/runs/queued
  API->>DB: 按认证身份过滤 QUEUED 单员工 Run
  DB-->>UI: FIFO 摘要页和 next_cursor
  U->>UI: 确认取消
  UI->>API: POST /api/v1/runs/{id}/cancel
  API->>DB: FOR UPDATE + submitter 校验
  alt 未被领取
    DB-->>UI: CANCELLED
  else Worker 已领取
    DB-->>UI: CANCELLING/最新状态
    W->>DB: 停止 Runtime 并写入终态
  end
```

### 索引、API 与并发

新增 migration `docs/migrations/V018__personal_run_queue_index.sql`，为现有 `runs` 增加 `idx_run_submitter_queue(platform_id,tenant_id,state,submitted_by_user_id,created_at,run_id)`，写中文 index COMMENT。将 state 放在 submitter 前面，使该索引不会替代 `fk_run_submitter(platform_id,tenant_id,submitted_by_user_id)` 的外键支持索引；回滚时只需删除新索引。不新增表/字段，不改历史 migration 或表列 COMMENT。MySQL 集成验证 `information_schema.STATISTICS` 和 `EXPLAIN`。

取消继续使用现有 `POST /api/v1/runs/{run_id}/cancel`。它以数据库事务和行锁重新校验 submitter/state；QUEUED→CANCELLED，STARTING/RUNNING→CANCELLING。前端仅在响应确认 CANCELLED 后移除；返回 CANCELLING 时明确显示“Run 已开始，正在取消”，终态显示真实状态。重复请求不重新运行 Runtime。

### Workbench UI 映射

在 `ConversationWorkbench` heading 加“排队任务”按钮及数量。打开 Modal/Drawer 后展示员工、Conversation 标题或 Session、排队时间、QUEUED 状态、“取消排队”，不展示 Prompt。取消前二次确认，请求中禁用重复操作。React Query 进入页面读取队列，焦点恢复/取消后刷新，弹层打开时每 10 秒刷新；列表错误有可重试入口，不能伪装为空。窄屏弹层接近全屏、独立滚动、键盘可操作。

| 原型 | React 映射 |
|---|---|
| heading 按钮和排队数 | Workbench header + queue query |
| FIFO 条目及员工/对话/等待时间 | Queue summary DTO/list |
| 取消确认框 | 现有 Ant Design Modal + cancel mutation |
| loading/empty/error/race/success | React Query 和 API 返回状态 |
| 租户身份/只看本人 | TenantContext 展示 + 后端 IdentityContext 授权 |

## API 与状态

- `GET /api/v1/runs/queued?limit&cursor` 返回 `{items,next_cursor,total}`；只列当前用户的 QUEUED 单员工 Run。
- `POST /api/v1/runs/{run_id}/cancel` 返回既有 Run 状态；后端再次校验提交者。
- UI 状态：LOADING、EMPTY、READY、ERROR、CANCEL_PENDING、CANCELLED、CANCELLING、ALREADY_TERMINAL。时间显示本地时区；状态以服务端为准。

## 权限、隐私、错误与可观测性

- SQL/JOIN 同时限定 platform 和 tenant；user 必须来自认证 IdentityContext。非本人 Run 走统一 404/未授权语义，不泄露存在性。
- response DTO 使用字段 allowlist；不返回 Prompt、消息正文、Secret、完整 Snapshot、Worker ID 或路径。
- GET 超时/失败显示错误和重试，不当作空队列。取消结果不确定时先重取 Run 状态；失败保留该项。
- metrics 记录查询耗时、页大小、错误类别、取消结果/耗时；不把用户内容设为标签。

## Migration Plan 与回滚

1. 预检并应用 V018 个人队列索引 migration；无数据迁移。
2. 部署 Backend 查询 API/Repository；旧 Web 不使用新端点时保持兼容。
3. 部署 Workbench 队列 UI，验证授权、分页、空/错误和取消竞态。
4. 回滚先撤 Web 入口，再撤 API；可选删除 V018 索引。保留已存 Run 和取消状态，不重新排队。

## Risks / Trade-offs

- [查询和 Worker 同时竞争同一 Run] → 取消端点行锁与真实状态响应为准，UI 不乐观标记完成。
- [历史 Run 无 submitter/Conversation binding] → 不纳入他人队列；可显示 Session 摘要或跳过不可安全归属记录。
- [新增索引带来少量写放大] → 单个覆盖索引，使用 EXPLAIN 与集成测试验证。
- [团队 Run 误显示在个人队列] → 查询排除 orchestration、task、parent Run 关联。

## Open Questions

无。本期队列仅针对当前用户的单员工 Conversation/Session Run；团队编排沿用专用工作台和取消 API。

## 已验证项、未验证项和验证命令

- 已验证：个人队列 Repository/API/取消回归与 migration 单测 68 passed；disposable MySQL migration runner 和个人队列 FIFO/隔离/取消集成合计 26 passed；Workbench React 测试 37 passed、Vite build、Ruff、OpenSpec strict、`git diff --check` 通过。
- MySQL integration 使用 `information_schema.STATISTICS` 检查索引列/COMMENT，以 `EXPLAIN` 确认索引命中，并覆盖跨用户/租户隔离、游标稳定性、取消后不再领取。完整结果记录在 `docs/验证记录.md`。
- 本地发布验收：主库无 QUEUED/STARTING/RUNNING/CANCELLING Run 时先备份，再从 schema version 17 应用 V018 到 18；Backend、3 个 Worker、Approval Worker 和 Web 已使用当前工作区重建并健康运行。`/api/health` 返回 ok，服务的 JS bundle 含“排队任务”和“取消排队”文案，`information_schema.STATISTICS` 显示 V018 六列及中文 COMMENT。
- Chrome 已在本地员工对话页面点击队列入口，确认空队列弹框背景为不透明白色。尚未在真实浏览器中取消一项排队任务；取消和领取竞态由自动化测试覆盖。真实身份中心、生产存储和多节点 Worker 仍不在本期范围。
