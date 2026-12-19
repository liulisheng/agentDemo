# 用户级沙箱并发执行槽位设计

## 背景与目标

现有 PER_USER 复用是单租约顺序复用，不是并发容量。一个 SandboxInstance 仅有 current_run_id/current_worker_id/fencing_token，Worker 也按同一 SandboxHandle 执行。多个对话并发共享此实例会共享进程、文件视图和运行凭据，不能简单放开租约。

一个用户只创建/持有一个 PER_USER SandboxInstance；多个 Conversation 的 Run 复用完全相同的 sandbox_instance_id，并在该实例对应的同一个 Docker 容器内并发占用独立执行槽位。禁止通过 `docker create` 为槽位增加容器。槽位拥有独立 Runtime 进程组、工具调用上下文、模型出站租约、取消目标和 fencing token；不把取消一个 Run 解释为停止整个 SandboxInstance。并发 CPU/内存/PID 使用由宿主容器总预算限制，槽位之间不承诺独立 cgroup。文件访问仍遵守既有 SandboxReuseScope：PER_USER 明确共享本人工作区，其他用户/租户隔离。Provider 未通过并发执行与逐 Run 取消验收时继续串行复用。

并发槽位上限是用户级总上限，不是 SandboxInstance 级上限。MySQL claim 必须锁定同租户用户的偏好行作为仲裁锁，并跨该用户全部活动宿主统计活动槽位；因此即使不同策略/异常状态下出现多个宿主，`effective_limit=1` 也不能被各宿主分别领取而绕过。默认偏好行在首次 claim 时建立，租户和用户边界以 owner hash 约束。

## 架构

```mermaid
flowchart LR
  Q[Run 队列] --> W[Run Worker]
  W --> L[并发槽位租约仓储]
  L --> S[唯一用户级 SandboxInstance]
  S --> A[实例内 Slot A · 独立 Run/process/egress]
  S --> B[实例内 Slot B · 独立 Run/process/egress]
  S --> C[实例内 Slot N · 独立 Run/process/egress]
  A --> P[Runtime Provider]
  B --> P
  C --> P
  W --> DB[(MySQL)]
  L --> DB
```

同一 SandboxInstance 内每个槽位必须拥有独立 Runtime 进程组、调用上下文、模型代理租约、取消目标和 fencing token。PER_USER 模式下，同一用户的 Run 有意共享用户级工作区；不得改变此现有语义。Harness Home 使用按用户命名的持久 Docker volume，并在卷内按平台/租户/Session 摘要创建独立 Home 子目录，使后续槽位和宿主重建可恢复同一 Session。由于槽位共享一个容器和容器 UID，这些 Home 子目录是运行上下文分离，不是同用户槽位之间的安全边界；跨用户和跨租户仍由不同宿主容器及 owner hash 隔离。Provider 必须能只终止一个槽位而保持其他槽位和 SandboxInstance 运行；工具凭据不以宿主环境变量共享，网络默认拒绝，模型 egress 按 Run 单独授权。

## 决策与排队流程

```mermaid
sequenceDiagram
  participant W as Worker
  participant DB as MySQL
  participant P as Sandbox Provider
  W->>DB: 原子申请用户宿主槽位
  DB-->>W: slot_id + fencing token
  W->>P: 在同一 SandboxInstance 中启动 Run 专属进程树
  P-->>W: slot runtime reference
  W->>P: 仅在本槽位运行 Run
  P-->>W: Run 结果
  W->>P: 只停止并销毁本槽位进程树
  W->>DB: 确认回收并释放槽位
  Note over W,DB: 同一 sandbox_instance_id 跨 Run 复用；所有槽位空闲后才计 idle TTL
```

Worker 必须先 claim Run 与 slot lease，再在现有 SandboxInstance 启动 Run 专属进程树，不创建新的 SandboxInstance。槽位耗尽时 Run 保持 QUEUED 并显示“等待用户并发槽位”；非隔离任务显示“等待 Worker”。仅当所有执行槽位释放后，用户级 SandboxInstance 才进入 idle TTL。同一 Session 仍受 session_runtime_leases 单活动 Run 约束，不允许并发写同一 Session；PER_USER 并发面向不同 Conversation，并沿用用户级共享工作区语义。

## 数据模型与 SQL

新增 `docs/migrations/V019__sandbox_execution_slots.sql`。所有表字段含中文 COMMENT，索引名稳定且索引写 COMMENT；rollback 删除新增表，不修改既有 runs/sandbox_instances。

表：`sandbox_execution_slots`，保存每个 Run 的并发槽位租约。表级 COMMENT 说明租户范围内的 Run 执行槽位，必须与宿主及其他槽位隔离。

| 字段 | 含义 | 约束/索引 |
|---|---|---|
| platform_id, tenant_id | 平台/租户边界 | 联合主键前缀 |
| slot_id | 槽位唯一标识 | 租户内主键组成 |
| sandbox_instance_id | 用户级宿主实例 | 联合索引，禁止暴露 API |
| run_id | 当前 Run | 租户内唯一；建立 Run 复合外键或一致性校验 |
| session_id | Run Session | 联合索引 |
| worker_id | 当前槽位租约持有者 | nullable，回收时清除 |
| fencing_token | 槽位单调令牌 | 非负；每次重新 claim 递增 |
| state | PROVISIONING/RUNNING/STOPPING/STOPPED/UNKNOWN | 非空 |
| lease_expires_at | 槽位租约到期 | 可空；活动槽位必填 |
| provider_slot_ref | Provider 不透明 Run 槽位引用 | 可空、加密/opaque，不返回客户端；签名引用包含宿主容器、Run 和 fencing token，不代表独立容器 |
| authorized_workspace_ids_json | 本 Run 可访问的 Workspace opaque ID 清单 | 仅保存 ID，不包含主机路径；用于 sibling lease 边界校验 |
| created_at, updated_at | 创建和更新时间 | updated_at 自动更新 |

表：`user_sandbox_concurrency_preferences`，保存用户在“我的任务”选择的并发偏好。表级 COMMENT 说明用户自助设置的 Run 并发上限。

| 字段 | 含义 | 约束/索引 |
|---|---|---|
| platform_id, tenant_id | 平台/租户边界 | 联合主键 |
| user_id | 当前用户 | 联合主键组成；API 从认证上下文写入 |
| max_concurrent_runs | 用户期望并发槽位数 | 1–10；服务端再以 Provider 实测容量裁剪 |
| created_at, updated_at | 偏好创建及更新时间 | 更新时间自动更新 |

主键 `(platform_id,tenant_id,slot_id)`；唯一键 `(platform_id,tenant_id,run_id)`；扫描索引 `(platform_id,tenant_id,sandbox_instance_id,state,lease_expires_at)`。Claim 先锁用户偏好主键行，再按宿主 owner hash 聚合活动槽位，从而跨 SandboxInstance 原子执行用户总额度。MySQL 集成测试检查 TABLES/COLUMNS 中文 COMMENT、索引 COMMENT、跨宿主并发 claim 与 EXPLAIN。此次无需 schema migration；V019 已有表和 owner hash 索引足以完成用户级仲裁。应用迁移前备份；回滚只在应用关闭并完成活动槽位回收后执行。

两表和每一列均需准确中文 COMMENT。API 仅使用认证身份确定用户；有效槽位数取用户偏好与 Provider 通过验收的上限的较小值。该偏好与 `max_active_sandboxes_per_user` 分开；PER_USER 并发启用时同一用户最多一个活动宿主，策略不兼容则排队。Session Home ID 由平台、租户和 Session ID 派生摘要，不新增 SQL 字段；Docker Provider 通过每用户持久卷中的 Session 子目录保存 Harness Home。用户偏好只在“我的任务”管理；默认运行环境页不增加这个入口。

## API、状态与权限

- `GET /api/v1/runs/sandbox-usage` 增加 user_active_slots、user_slot_limit、slot_waiting_run_ids。
- `GET/PUT /api/v1/runs/sandbox-concurrency` 读取/更新当前用户偏好；user_id 不接受请求体覆盖，服务端限制在 1–10 和 Provider 上限内。
- Run 活动摘要带 queued_wait_reason；`sandbox-usage` 汇总返回本人活动槽位数/有效上限和等待 Run ID。页面不显示 slot_id/provider_slot_ref。
- 隔离、租户、user、Conversation ACL 从认证上下文获取；用户只能停止本人 Run 的独立槽位。用户不能指定 Worker、sandbox ref、槽位并发度或 fencing token。
- Provider 必须在 capability registry 明示 concurrent_isolated_execution、persistent_runtime_session_home、concurrent_workspace_access 和 per_run_model_egress；缺少证明则拒绝并发配置，退回串行执行。

## 现有页面与实现映射

| 现有入口 | 当前内容 | 本期原型/实现增量 |
|---|---|---|
| /enterprise/runtime-environment → 默认运行环境 → 租户执行隔离 | 执行方式、复用范围、Provider、RuntimeClass、活动沙箱实例上限、空闲 TTL、网络策略 | 保持现有字段和行为，不增加个人 Run 并发偏好 |
| /enterprise/my-tasks → 我的任务 | 运行中、排队中、空闲沙箱 | 增加个人并发偏好控件和用户级槽位占用汇总；排队项标记“等待用户并发槽位”；空闲沙箱区域沿用现有实现 |

原型以现有 MyTasksPage、ManagementLayout 和其 CSS 为视觉/层级基线；并发偏好直接放在现有“我的任务”页面，不新增 Tab、导航菜单或默认运行环境配置。运行环境页原有的每用户沙箱实例上限和 idle TTL 保持独立，不替代 Run 并发槽位偏好。

## 异常、幂等与可观测性

claim 使用事务锁和唯一 Run slot 约束；重复 claim 返回既有状态而不创建第二槽。过期 slot 提升 fencing 后转 STOPPING，再 stop/inspect/destroy，确认回收后释放配额。单槽位 UNKNOWN 只隔离该 Run，不影响其它有效槽位。停止/销毁不确定则保留额度并重试，不自动复用。

审计记录 slot 生命周期、Run、fencing token、Provider 能力决策和稳定错误类别；不记录 Prompt、文件路径、SecretRef 或 Provider 凭据。日志指标包括槽位占用/上限、排队时长、slot provision/cleanup latency、围栏拒绝次数和未知回收数。Runtime 结果未知时追加受限诊断日志：Run ID、失败边界、模型出站请求数、最后 HTTP 状态和异常类型；不记录请求/响应正文、endpoint、凭据或用户文本。该日志用于区分 Worker egress、Controller WebSocket 和 Runtime 回执中断，不改变 UNKNOWN 的终态语义，也不触发重试。

PER_USER sibling Run 复用 Workspace lease 时，Collector 通过 SandboxExecutionSlotRepository 校验 owner/sibling 两个活动槽位同属同一 SandboxInstance 且都授权目标 Workspace，再以当前 Run/Worker 身份读取和登记文件；只有最后一个 slot 释放后才统一释放共享 Workspace leases。Runtime 已返回确定结果后，共享 Conversation 文件收集属于旁路步骤；收集错误只写脱敏日志并继续持久化已确认的 Runtime 结果，不把文件收集异常转成 UNKNOWN 或自动重放。

## 迁移与回滚

1. 迁移创建 slot 表和个人偏好表，每用户槽位偏好默认为 1。
2. 部署支持 slot lease API 与 Provider adapter；Provider 并发能力默认关闭。
3. 完成逐槽进程取消、出站租约、用户/租户边界和资源总预算测试后开放个人偏好上限。
4. 回滚先关闭并发新 claim，等待槽位归零/回收，再回退服务和 migration。不得删除仍有活动槽位的表。

## 原型与验收

原型：`docs/原型/用户级沙箱并发槽位.html`。并发偏好和槽位占用都映射到现有 MyTasksPage；运行环境页面保持现状。沿用 ManagementLayout、MyTasksPage 与现有 CSS 的配色、圆角、间距、字体和窄屏断点，不新增 Tab 或导航。

修订前基线曾使用逐槽子容器，该实现已不符合当前规格并由本次变更替换。修订后聚焦测试 96 项通过、1 项跳过；MySQL disposable integration 1 项通过；Docker opt-in integration 通过，确认双槽同容器、单槽停止不影响 sibling、Session Home 可恢复。全量后端套件此前为 630 项通过、107 项跳过、9 项失败，失败涉及 Runtime 依赖配置、部署/Reasoning API 等区域。此次标准 Compose backend、Sandbox Runtime、Controller 和 Web 镜像均构建成功并已重启；聚焦测试、OpenSpec strict 和 `git diff --check` 通过。未验证项包括 runsc、多槽位持续负载、真实生产部署逐级 rollout、Kubernetes 槽位控制；每用户 Harness Home Docker volume 尚无自动过期回收。

验证命令：

```bash
backend/.venv/bin/ruff check src/agent_platform/adapters/sandbox/controller_protocol.py src/agent_platform/adapters/sandbox/controller_server.py src/agent_platform/adapters/sandbox/docker.py src/agent_platform/adapters/sandbox/remote_docker.py src/agent_platform/application/control_plane.py src/agent_platform/application/conversation_workspaces.py src/agent_platform/domain/execution_slot.py src/agent_platform/infrastructure/execution_slot_repository.py src/agent_platform/infrastructure/mysql_execution_slot_repository.py src/agent_platform/infrastructure/mysql_workspaces.py src/agent_platform/ports/execution_slot_repository.py src/agent_platform/workers/run_worker.py
backend/.venv/bin/python -m compileall -q backend/src/agent_platform
backend/.venv/bin/pytest -q backend/tests/test_concurrent_run_workspace_leases.py backend/tests/test_sandbox_concurrency_preferences.py backend/tests/test_conversation_workspaces.py backend/tests/test_docker_sandbox_provider.py backend/tests/test_remote_docker_sandbox_provider.py backend/tests/test_run_worker_repository_contract.py backend/tests/test_sandbox_controller_protocol.py backend/tests/test_sandbox_controller_server.py backend/tests/test_sandbox_runtime_executor.py backend/tests/test_migration_design.py backend/tests/test_migration_preflight.py
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx && npm run build)
openspec validate concurrent-run-sandbox-slots --strict
git diff --check
```
