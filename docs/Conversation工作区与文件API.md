# Conversation 工作区与文件清单

状态：领域策略、租户 MySQL 清单仓储和 fencing、受控 MCP 文件工具、Worker Runtime 注入、Artifact Collector、Conversation 文件/产物 API、Deployment 文件策略配置和单员工文件面板已实现。Fake Worker 与 disposable MySQL 的最终验收仍按 OpenSpec 5.x 任务执行。

## 功能说明与使用角色

- 租户管理员：为员工 Deployment 选择已发布 WorkspaceProfile；决定是否开放读取、创建、编辑和当前会话内删除，并设置类型、配额和保留范围。
- Conversation 参与者：查看本会话允许展示的文件与 Artifact；新 Run 只使用 Conversation 创建时固定的 Profile 版本。
- Run Worker：以 Run/Worker/fencing token 租约访问工作区；不接受宿主路径或其他租户的 WorkspaceRef。
- Artifact Collector：把文件快照写入租户 ObjectStore，再创建不可变 Artifact；工作区清理不移除 READY Artifact。

## 架构图

```mermaid
flowchart LR
  Admin[租户管理员] --> Config[Deployment + WorkspaceProfile]
  User[Conversation 参与者] --> API[工作区服务]
  Config --> DB[(MySQL Workspace Profile)]
  API --> DB
  API --> Lease[Run/Worker fencing 租约]
  Lease --> FS[Workspace Provider]
  FS --> Harness[受控文件 MCP 工具]
  Harness --> FS
  FS --> Collector[Artifact Collector]
  Collector --> Store[ObjectStore]
  Collector --> Artifact[MediaAsset + ExecutionArtifact]
```

## 状态流程

```mermaid
stateDiagram-v2
  [*] --> INIT
  INIT --> READY
  READY --> LEASED
  LEASED --> READY: 同一 fencing token 释放
  LEASED --> LEASED: 到期后更高 token 接管
  READY --> DELETING
  DELETING --> DELETED
  LEASED --> FAILED
  state 文件清单 {
    [*] --> ACTIVE
    ACTIVE --> TOMBSTONED: 删除权限 + 用户本轮明确指定文件
    TOMBSTONED --> ACTIVE: 7 天内恢复且目标路径空闲
    TOMBSTONED --> GC_PENDING: 超过 7 天
    GC_PENDING --> DELETED: Provider 清理完成
  }
```

任何文件修改都需匹配当前租约的 `run_id + worker_id + fencing_token` 和预期 `manifest_revision`。旧 Worker 或过期租约写入返回 `WORKSPACE_STALE_FENCE`；清单修订变化返回 `WORKSPACE_REVISION_CONFLICT`。

## 数据模型

| 对象 | 主要字段 | 租户/约束 |
|---|---|---|
| `workspace_profiles` | mode、policy_json、文件操作、扩展名和配额 | 由 `(platform_id, tenant_id, profile_id, version)` 固定；NO_FILES 不授权文件操作 |
| `conversation_workspaces` | conversation/profile 精确版本、opaque storage_ref、manifest revision、quota/used bytes、状态、Run 租约和 fencing token | 一租户 Conversation 唯一；复合外键关联 Conversation/Profile/Run；不存宿主路径 |
| `conversation_workspace_files` | NFC 相对路径、活动路径摘要、MIME、大小、SHA-256、Artifact/Run 来源、ACTIVE/TOMBSTONED/GC_PENDING/DELETED | `(platform_id, tenant_id, workspace_id)` 复合键；活动路径摘要唯一；正文不存 MySQL |
| `execution_artifacts` | 不可变文件快照和来源 | 复用现有 Artifact/MediaAsset/ObjectStore；删除工作区文件不删除 Artifact |

V016 正向/回滚 SQL 为 `docs/migrations/V016__conversation_workspaces.sql` 和 `docs/migrations/V016__conversation_workspaces.down.sql`。表和字段中文 COMMENT 由 MySQL 集成测试通过 `information_schema.TABLES`、`information_schema.COLUMNS` 验证。

## 服务接口和稳定错误

目前领域服务位于 `backend/src/agent_platform/application/conversation_workspaces.py`，仓储端口为 `backend/src/agent_platform/ports/workspace_repository.py`。核心方法：

- `ensure_workspace(...)`：参与者校验、SINGLE_AGENT/WorkspaceProfile 检查和 Conversation 工作区幂等创建。
- `acquire_lease(...)` / `release_lease(...)`：按 Run、Worker、fencing token 建立和释放短期租约。
- `record_file(...)`：检查相对路径、扩展名、单文件上限、创建/编辑权限和清单修订；只写文件元数据，不接收 ObjectStore 正文。
- `delete_file(...)`：需 Profile 的独立 `delete` 权限和本轮明确的用户指令；tombstone 仅作用于当前工作区。Harness MCP Tool 在同一隔离工作区执行软删除，7 天内通过 `workspace_restore` 恢复。
- `restore_file(...)`：7 天内恢复；同名冲突拒绝覆盖。
- `list_files(...)`：要求当前用户是 Conversation 参与者且 Profile 允许 read。

稳定错误：`WORKSPACE_POLICY_DISABLED`、`WORKSPACE_POLICY_CONFLICT`、`WORKSPACE_OPERATION_DENIED`、`WORKSPACE_QUOTA_EXCEEDED`、`WORKSPACE_STALE_FENCE`、`WORKSPACE_LEASE_HELD`、`WORKSPACE_REVISION_CONFLICT`、`WORKSPACE_FILE_EXPIRED`、`WORKSPACE_FILE_NAME_CONFLICT`。

已实现的 Web API：

- `GET /api/v1/conversations/{conversation_id}/workspace`
- `GET /api/v1/conversations/{conversation_id}/workspace/files?include_deleted=false`
- `GET /api/v1/conversations/{conversation_id}/artifacts?cursor=&limit=50`
- `GET /api/v1/workspace-profiles/{profile_id}/versions/{version}`
- `POST /api/v1/deployments/{deployment_id}/workspace-profile`：管理员创建该 Deployment 下一配置修订的文件策略版本；随后由 runtime-config PUT 固定该 profile 版本。

HTTP 路由不接收宿主路径或任意 `object_ref`；预览/下载复用现有 Artifact 授权 API，并校验 Conversation participant、READY/DELIVERED 状态和 visibility。文件变更通过员工受限 Tool 发起，而不是由浏览器直接写工作区。

工作台右侧用一个“会话文件”主列表呈现工作区副本和对应 Artifact。工作区文件与其 `artifact_id` 精确关联的最新 Artifact 合并为一行；未关联活动 WorkspaceFile 的 Artifact 收在默认折叠的“历史交付版本”区，不按 basename 猜测文件关系。列表可独立滚动；Artifact 分页按创建时间倒序，每页最多 100 条，SCANNING 状态自动刷新，只有 READY 状态显示预览/下载入口。预览使用大尺寸只读 Modal，标题和关闭/下载操作保持可见，正文区域独立滚动；Esc 关闭后焦点回到预览按钮。管理员可在 Deployment 运行配置内配置文件能力、操作 allowlist、扩展名、文件/总量配额和删除恢复天数，成员只读；保存创建新的 WorkspaceProfile 版本并写入 Deployment runtime config，已创建 Session 的 profile 快照不变。删除后的文件在恢复期内标记为 TOMBSTONED，列表中的“请员工恢复”会提交一条会话消息，由员工受限工具在原工作区恢复；浏览器本身不写工作区。

Run 进入终态后，工作台刷新当前 Conversation 的工作区与 Artifact 查询，显示刚完成收集的文件。员工答复内的 `[文件名](...)` 或 `[下载：文件名](...)` 仅作为 UI 引用：前端按显示文件名或目标文件 basename 在该 Conversation 授权 Artifact 列表中解析同名 READY Artifact，再使用该 Artifact ID 调用现有下载接口；原始 Markdown href 不作为 URL 打开。若对应文件仍在 SCANNING、失败或不存在，则显示不可用提示并保持无下载请求。

Run 进入终态后，工作台刷新当前 Conversation 的工作区与 Artifact 查询，显示刚完成收集的文件。员工答复内的 `[下载：文件名](...)` 仅作为 UI 引用：前端在本 Conversation 已授权 Artifact 列表中解析同名 READY Artifact，再使用该 Artifact ID 调用现有下载接口；原始 Markdown href 不作为 URL 打开。若对应文件仍在 SCANNING、失败或不存在，则显示不可用提示并保持无下载请求。

## 权限与保留

- 每次请求按平台、租户、Conversation participant、Profile 精确版本、Run lease 和 manifest revision 校验。
- 工作区工具只允许已授权的 read/create/edit/delete；删除默认关闭；仅用户本轮明确指定后软删除当前 Conversation 工作区普通文件，7 天后进入 GC。创建/编辑遵循管理员固定 allowlist 与容量策略。
- 终端、工作目录切换、任意宿主文件和网络能力保持关闭。DeepSeek SDK `cwd` 只作为相对路径起点，不作为根目录安全边界；MCP 文件工具负责强制相对路径和根目录校验。
- 文件 Artifact READY 后独立于工作区保留；任何清理都不能删除 Artifact 引用的对象。

## 验收命令

```bash
python -m pytest backend/tests/test_app_configuration.py backend/tests/test_deployment_runtime_config_api.py backend/tests/test_workspace_api.py backend/tests/test_workspace_artifacts.py backend/tests/test_conversation_workspaces.py backend/tests/test_control_plane_workspaces.py backend/tests/test_migration_preflight.py backend/tests/test_runtime_adapter.py -q
python -m pytest harness-engine/tests/test_workspace_tools.py harness-engine/tests/test_deepseek_engine.py harness-engine/tests/test_mcp_server.py -q
python -m pytest backend/tests/integration/test_mysql_migration_runner.py backend/tests/integration/test_mysql_conversation_workspaces.py backend/tests/integration/test_mysql_catalog_repository.py -q
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx --reporter=dot && npm run build)
openspec validate single-agent-conversation-file-workspace --strict
git diff --check
```

MySQL 集成测试要求使用 disposable MySQL 并设置 `AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE=1`，确认 V016 表/列中文注释、活动路径唯一索引、跨租户拒绝、RunSnapshot 恢复、租约写入、tombstone/restore、同 Session workspace_ref 幂等、MediaAsset 和 Artifact 版本幂等。工具路径边界、租约 fencing、Profile 权限与 RunSnapshot 绑定、Fake Worker Artifact 收集已有定向测试。实际发布环境已用 DeepSeek Harness MCP 成功生成会话文件并验证 Artifact READY、预览和下载；并发取消和多实例 Worker 压力仍未验证。
