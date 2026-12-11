# execution-observability Specification

## ADDED Requirements

### Requirement: Reasoning payload retention is tenant policy controlled

系统 SHALL 在 Run 创建时固化租户思考链保存策略；策略至少包含启用开关、保留天数、单 Run 大小上限和脱敏规则版本。默认策略关闭，未启用时不得创建思考正文对象。

#### Scenario: Administrator enables encrypted reasoning retention

- **WHEN** 当前租户 owner/admin 开启思考链保存，且 ObjectStore 已启用加密
- **THEN** 后续新 Run 固化该策略并允许捕获 reasoning 正文；历史 Run 不被补写正文

#### Scenario: Non-admin cannot change retention policy

- **WHEN** 普通成员提交策略更新
- **THEN** API 返回权限拒绝，策略、已有 Run 和 ObjectStore 均不发生变化

#### Scenario: Encryption is unavailable

- **WHEN** 管理员尝试开启策略但 ObjectStore 未启用加密
- **THEN** API 返回明确的加密配置错误，不允许保存启用状态

### Requirement: Reasoning payload is isolated from ordinary observability

系统 SHALL 将思考正文保存在租户范围的加密 ObjectStore 中，普通 Trace、Usage、Message 和审计 payload 只保存阶段、状态、引用、哈希、大小、密钥版本、脱敏版本和保留期限。

#### Scenario: Reasoning events are captured

- **WHEN** Runtime 返回明确标记的 reasoning 事件且 Run 策略已启用
- **THEN** 系统按 sequence 聚合正文，执行脱敏和大小限制后保存加密对象，并幂等写入 Run 调试索引

#### Scenario: Runtime returns no reasoning content

- **WHEN** 引擎只返回 reasoning token 或结构化阶段而没有 reasoning 正文
- **THEN** Trace 保留阶段和用量状态，调试索引标记 `UNAVAILABLE`，不伪造正文

#### Scenario: Capture failure does not fail the Run

- **WHEN** 脱敏、对象上传或调试索引写入失败
- **THEN** Run 按 Runtime 结果完成，调试索引标记 `UNAVAILABLE` 或保留可重试状态，错误中不包含正文

### Requirement: Reasoning views are redacted and bounded

系统 SHALL 提供 `USER_SAFE` 与 `ADMIN_DEBUG` 两种展示级别；两者都必须过滤凭据、SecretRef、隐藏 Prompt、完整工具参数、完整工具返回和其他租户内容，并按 UTF-8 字节上限截断。

#### Scenario: Participant reads user-safe reasoning

- **WHEN** Conversation 参与者读取自己有权 Run 的思考链
- **THEN** API 只返回 `USER_SAFE` 内容、状态、序列、时间和脱敏元数据

#### Scenario: Administrator reads admin-debug reasoning

- **WHEN** 当前租户 owner/admin 读取有权 Run 的思考链
- **THEN** API 返回 `ADMIN_DEBUG` 内容和脱敏/截断元数据，但不返回凭据或跨租户内容

#### Scenario: Tool payload and short hidden instructions are redacted

- **WHEN** reasoning 事件重复同次 Run 的工具参数/返回内容，或命中短隐藏指令
- **THEN** 系统在 USER_SAFE 与 ADMIN_DEBUG 两种视图都过滤完整工具输入/输出，并清除隐藏指令文本

#### Scenario: Payload exceeds the configured limit

- **WHEN** 聚合正文超过 Run 固化的 `max_bytes`
- **THEN** 系统按 UTF-8 边界保留前缀并将状态设为 `TRUNCATED`，结构化 Trace 和 Run 结果不受影响

### Requirement: Reasoning lifecycle is explicit and retryable

系统 SHALL 使用 `DISABLED`、`CAPTURING`、`AVAILABLE`、`TRUNCATED`、`UNAVAILABLE`、`EXPIRED`、`DELETED` 表示思考链生命周期，并支持按保留期限清理和管理员提前删除。

#### Scenario: Retention worker expires a payload

- **WHEN** 当前时间超过 `retention_expires_at`
- **THEN** 清理任务删除加密对象并将索引标记为 `EXPIRED`；Conversation 和普通 Trace 仍可读取

#### Scenario: Administrator deletes a payload

- **WHEN** owner/admin 删除 `AVAILABLE` 或 `TRUNCATED` 思考链
- **THEN** 系统先阻止后续读取并将索引设为 `DELETED`，再删除正文；删除失败保留 `DELETED + object_ref` 供 Worker 重试，成功后清空引用且不删除 Conversation/Trace

#### Scenario: Terminal Run leaves capture incomplete

- **WHEN** Run 已进入 `SUCCEEDED`、`FAILED`、`CANCELLED` 或 `UNKNOWN`，且思考链索引超过 5 分钟仍为 `CAPTURING`
- **THEN** 清理 Worker 通过 `CAPTURING` compare-and-set 将索引收敛为 `UNAVAILABLE`；若捕获已完成则不覆盖，仍在运行或等待审批的 Run 不受影响

#### Scenario: Capture upload finishes after revocation

- **WHEN** 管理员删除或终态清理已将索引改为 `DELETED`/`UNAVAILABLE`，随后较慢的 ObjectStore 上传完成
- **THEN** 正文不得恢复可读；上传对象立即删除，若删除失败则将引用挂入 `DELETED`/`UNAVAILABLE + object_ref` 清理队列供 Worker 重试

#### Scenario: Duplicate completion is retried

- **WHEN** 同一个 Run 因 Worker 重试或旧 fencing token 重复提交思考链
- **THEN** `run_id + payload_kind=REASONING` 唯一约束保证只保留一份索引和正文引用
