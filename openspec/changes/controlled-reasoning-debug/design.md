# Design

## Context

现有工作台已经能从 Run Trace 映射思考、上下文、工具、审批和答复阶段，但员工工作台把内部事件放入折叠详情，团队工作台只把任务和编排事件放在主时间线。项目已经提供租户范围的加密 ObjectStore、RawPayloadPolicy、MediaAsset 元数据和基于 owner/admin 的权限边界，本变更将这些能力扩展到可控思考链。

本设计必须同时满足两类需求：

1. 普通用户需要足够的思考链来定位自己 Conversation 的理解偏差、工具选择和错误结论。
2. 思考链正文不能扩散隐藏 Prompt、凭据、完整工具数据或其他租户内容。

原始思考正文不进入普通 Message、Trace、Usage 或审计 payload。正文只作为独立加密调试对象保存，MySQL 保存引用和元数据。

## Goals / Non-goals

### Goals

- 员工和团队主时间线显示结构化阶段。
- 普通用户可查看自己发起或参与 Conversation 的 `USER_SAFE` 思考链。
- 租户 owner/admin 可查看和删除当前租户有权 Run 的 `ADMIN_DEBUG` 思考链。
- 新 Run 的策略快照、加密保存、脱敏、大小限制、过期清理和幂等行为可审计。
- Router、成员和 Finalizer 通过子 Run 独立展示思考链。
- 保持现有 SINGLE_AGENT/TEAM、Trace、Usage、审批和租户边界。

### Non-goals

- 不展示隐藏 Prompt、SecretRef、API Key、完整工具参数或完整工具返回。
- 不保证所有 EngineProvider 都返回原始 reasoning；没有正文时只返回阶段和稳定状态。
- 不允许前端绕过后端权限读取对象引用。
- 不支持跨租户复制或导出思考链。

## Architecture

```mermaid
flowchart TD
    Policy[租户思考链策略] --> Snapshot[Run 创建时固化策略]
    Snapshot --> Runtime[RuntimeAdapter]
    Runtime --> Summary[结构化阶段映射]
    Runtime --> Capture[ReasoningCapture]
    Summary --> Trace[普通 Trace / 主时间线]
    Capture --> Redact[USER_SAFE / ADMIN_DEBUG 脱敏]
    Redact --> Encrypt[加密 ObjectStore]
    Encrypt --> Index[MySQL 调试索引]
    Index --> UserAPI[参与者思考链 API]
    Index --> AdminAPI[管理员调试 API]
    UserAPI --> UserUI[员工/团队主时间线]
    AdminAPI --> AdminUI[管理员调试面板]
    Index --> GC[保留期限清理 Worker]
```

### 组件边界

- `ReasoningPolicyService`：读取、更新并校验租户策略；策略只影响新 Run。
- `ReasoningCapture`：只接收 Runtime 明确标记的 reasoning 事件，按 Run 聚合，限制大小并提交加密对象。
- `ReasoningRedactor`：从正文和事件元数据中移除隐藏 Prompt、SecretRef、凭据、完整工具参数/返回和不属于当前租户的内容，生成展示级别。
- `ReasoningPayloadRepository`：按 platform/tenant/run 查询索引，负责幂等写入、状态变更和过期清理。
- `ReasoningAccessService`：执行 Conversation participant、团队参与者、owner/admin 和跨租户授权判断；不把 object_ref 直接交给浏览器。
- `ConversationWorkbench`：展示结构化阶段和 `USER_SAFE` 思考链入口。
- `TeamWorkbench`：展示 Router/成员/Finalizer 子 Run 的阶段和独立思考链入口。

## Data Model

### 租户策略表 `debug_reasoning_policies`

| 字段 | 说明 |
|---|---|
| `platform_id` / `tenant_id` | 租户复合范围，禁止跨租户读取 |
| `enabled` | 是否为新 Run 保存思考链，默认关闭 |
| `retention_days` | 1～30 天的保留时长 |
| `max_bytes` | 单 Run 允许保存的最大字节数 |
| `redaction_version` | 当前脱敏规则版本 |
| `updated_by` / `updated_at` | 最后修改人和时间 |

### Run 思考链索引表 `run_debug_reasoning_payloads`

| 字段 | 说明 |
|---|---|
| `payload_id` | 思考链索引稳定标识 |
| `platform_id` / `tenant_id` | 租户复合范围 |
| `run_id` | 员工、Router、成员或 Finalizer Run |
| `orchestration_id` / `task_id` | 可选团队父编排和任务关联 |
| `payload_kind` | 固定为 `REASONING` |
| `object_ref` | 加密 ObjectStore opaque 引用 |
| `content_sha256` / `size_bytes` | 正文摘要和大小 |
| `encryption_key_version` | 对象加密密钥版本 |
| `redaction_version` | 生成正文时的脱敏版本 |
| `status` | `DISABLED/CAPTURING/AVAILABLE/TRUNCATED/UNAVAILABLE/EXPIRED/DELETED` |
| `retention_expires_at` | 自动清理时间 |
| `created_at` / `deleted_at` | 生命周期时间 |

正文使用既有 `RawPayloadPolicy` 和加密 ObjectStore，MySQL 不保存正文。`run_id + payload_kind` 唯一约束保证重复完成、重试和旧 fencing token 不会产生重复索引。

## Data Flow

1. 创建 Run 时读取租户策略并将 `enabled`、`retention_days`、`max_bytes`、`redaction_version` 写入 Run 快照。
2. RuntimeAdapter 返回事件；ControlPlane 同时生成结构化 Trace 和交给 `ReasoningCapture` 的 allowlist reasoning 内容。
3. `ReasoningCapture` 只接受 `reasoning/*`、`assistant/reasoning` 等明确 reasoning 事件，不从普通模型消息、工具 payload 或系统消息猜测正文。
4. 运行结束后，捕获器执行脱敏、UTF-8 大小限制和序列整理；超出上限时保存前缀并标记 `TRUNCATED`。
5. 正文通过加密 ObjectStore 写入，随后在同一租户范围写入索引；对象成功而索引失败时交给 GC 清理孤儿对象。
6. 普通 Trace 只保存阶段、状态、时间、引擎和稳定摘要；Run 失败不因可选调试对象失败而改变终态。
7. 参与者 API 返回 `USER_SAFE`；管理员 API 返回 `ADMIN_DEBUG`。API 读取时再次校验 Conversation/Team/Run 授权。
8. 过期 Worker 按 `retention_expires_at` 删除对象并把索引转为 `EXPIRED`；管理员删除转为 `DELETED`。

## API and State

```http
GET /api/v1/runtime-debug/reasoning-policy
PUT /api/v1/runtime-debug/reasoning-policy
GET /api/v1/runs/{run_id}/reasoning
DELETE /api/v1/runs/{run_id}/reasoning
GET /api/v1/orchestrations/{orchestration_id}/reasoning
```

- 普通用户只能读取自己发起或参与 Conversation 的 `USER_SAFE`。
- owner/admin 可以读取当前租户有权 Run 的 `ADMIN_DEBUG`，并修改策略/删除正文。
- 跨租户和不属于参与范围的 Run 按资源不存在处理。
- 调试正文不可用于创建新 Message、修改 Run、调用工具或改变 Task 状态。

思考链状态不改变 Run 状态：

```text
DISABLED -> CAPTURING -> AVAILABLE
                         -> TRUNCATED
                         -> UNAVAILABLE
AVAILABLE -> EXPIRED
AVAILABLE -> DELETED
```

引擎不返回 reasoning 时直接为 `UNAVAILABLE`；策略关闭时为 `DISABLED`。

## Frontend and Prototype Mapping

- 原型基线：`docs/原型/思考链与管理员调试.html`。
- 员工主时间线：阶段卡片显示“思考中/上下文准备/工具调用/结果汇总”，参与者可点击“查看思考链”。
- 团队主时间线：Router、成员、Finalizer 各自显示阶段和“查看思考链”，正文按子 Run 分离。
- 管理员策略面板：开关、保留天数、单 Run 上限、加密状态和二次确认。
- 管理员调试面板：Run/成员/引擎/状态/脱敏版本/保留期限/正文、删除按钮。
- 普通用户不渲染管理员策略入口和 `ADMIN_DEBUG` 标识。
- 原型必须覆盖成员、管理员、加载、空、失败、过期、截断、引擎不支持和只读状态；键盘操作使用原生按钮、选择框、`dialog` 和可展开区域。

## Permissions and Security

- 以后端 `IdentityContext` 为唯一授权来源，不使用客户端自报 tenant。
- Conversation participant 校验覆盖员工对话和团队对话；团队正文读取还要验证成员的 Conversation 参与范围。
- owner/admin 才能修改策略和删除正文；普通用户只能读取 `USER_SAFE`。
- object_ref 只在后端内部使用，API 返回 payload 元数据和正文，不发出可绕过授权的长期 URL。
- 凭据、SecretRef、隐藏 Prompt、完整工具参数/返回和其他租户字段在捕获和读取两侧都做过滤。
- 审计只记录 actor、tenant、run、payload、view、结果和状态，不记录正文。
- API 默认禁用缓存；调试正文响应设置 `Cache-Control: no-store`，服务端日志不写正文。

## Error Handling, Retry and Idempotency

- ObjectStore 未启用加密时拒绝开启策略；已开启策略运行中存储失败则 Run 正常完成、载荷标记 `UNAVAILABLE`。
- 识别 provider 不支持 reasoning 时不重试捕获，保留结构化阶段和不可用原因。
- 单 Run 超限时按 UTF-8 字节边界截断，状态为 `TRUNCATED`，不影响答复。
- 相同 Run 的重复完成、Worker 重试和旧 fencing token 使用唯一约束和 compare-and-set 防重。
- 删除和过期清理先更新状态，再删除对象；删除失败保留可重试任务。
- 权限拒绝、跨租户和不存在统一返回稳定 `RESOURCE_NOT_FOUND`，不泄露资源存在性。

## Observability

- 普通 Trace 继续记录结构化阶段、状态、时间、引擎、ModelRoute 和 reasoning token 状态。
- 新增安全日志字段：`payload_id`、`run_id`、`view`、`status`、`redaction_version`、`size_bytes`、`retention_expires_at`、`error_code`。
- 指标包括捕获成功率、脱敏失败数、截断数、过期清理数、跨租户拒绝数和管理员读取次数。
- 不记录 reasoning 正文、Prompt、SecretRef、工具参数/返回和对象密钥。

## Migration and Rollback

- 新增 `V015__controlled_reasoning_debug.sql` 与对应 down migration；所有表/字段/索引使用中文 COMMENT。
- 正向迁移创建策略表和 Run 调试索引，给历史 Run 默认 `DISABLED`，不回填历史正文。
- 部署顺序：先部署兼容新索引但仍只返回结构化阶段的后端，再部署捕获/策略 API，最后部署前端入口。
- 回滚前端后，既有消息和 Trace 仍可读；回滚后端保留加密对象和索引，禁止旧代码读取正文，待新版本恢复后按保留策略清理。
- 不能删除仍被调试索引引用的 ObjectStore 对象；迁移失败只回滚未提交的 DDL，不改写已应用 migration。

## Verified / Unverified

### 已验证

- 既有 `LocalRawPayloadStore` 支持加密、租户隔离、保留期限和删除。
- 既有 `RawPayloadPolicy` 默认关闭且 MySQL 只保存对象元数据。
- 员工工作台和团队工作台已有阶段、任务、事件和权限样式基线。
- 现有 Fake Runtime 已生成 reasoning 起止事件，Trace 映射已有思考阶段摘要。

### 未验证

- 真实 DeepSeek/Codex Provider 的 reasoning 正文事件字段和脱敏边界。
- 新增 MySQL 表与 `information_schema` 中文 COMMENT 验证。
- 普通用户参与者权限和团队子 Run 聚合 API。
- 加密思考链在真实 Run Worker 重启、重试、过期清理和对象存储故障中的行为。
- HTML 原型与真实 React 实现的逐项视觉差异，需要实施后复核。

## Verification Commands

```bash
python - <<'PY'
from html.parser import HTMLParser
from pathlib import Path
HTMLParser().feed(Path('docs/原型/思考链与管理员调试.html').read_text())
print('HTML parser: OK')
PY
node --check /tmp/controlled-reasoning-debug-prototype.js
git diff --check
```

实施阶段还需补充：

```bash
cd frontend && npm test -- --run src/features/platform/ConversationWorkbench.test.tsx src/features/platform/TeamWorkbench.test.tsx
cd backend && python -m pytest tests/test_raw_payload_policy.py tests/test_reasoning_debug_api.py tests/integration/test_mysql_reasoning_debug.py -q
```
