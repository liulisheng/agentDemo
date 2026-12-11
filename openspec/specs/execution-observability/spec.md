# execution-observability Specification

## Purpose

为每次 Agent 执行提供可检索的端到端链路，使平台能够还原 Session、Run、上下文、记忆、模型调用、工具调用、审批、沙箱和消息投递过程。

## Requirements

### Requirement: Every run has a correlated trace
系统 SHALL 为 Session 和 Run 生成稳定 trace_id，并为上下游操作生成可关联的 span_id、parent_span_id、turn_id 和时间戳。

#### Scenario: Session to model trace
- **WHEN** 用户消息触发一次 Run 并完成模型调用
- **THEN** 查询 Run 时间线可以按父子关系看到 Session、Context、Memory 和 Model Span

### Requirement: Model calls are observable
系统 SHALL 记录每次模型调用的引擎、模型路由、供应商请求引用、开始结束时间、状态、Token Usage 和内容引用。

#### Scenario: Multiple model calls in one run
- **WHEN** Agent 因工具调用进行两次模型调用
- **THEN** 同一 Run 下存在两个独立 Model Span，并能分别统计耗时和用量

### Requirement: Tool calls are observable
系统 SHALL 记录工具名称、协议类型、版本、输入输出引用、审批引用、状态、耗时、错误类别和重试次数。

#### Scenario: Tool failure
- **WHEN** MCP 工具调用超时
- **THEN** Trace 显示 Tool Span 为 failed，包含超时类别，并关联后续 Run 状态

### Requirement: Raw payload retention is policy controlled
系统 SHALL 通过租户或项目数据策略控制是否保存完整模型和工具入参出参；完整内容必须使用加密对象引用，普通索引不保存正文。

#### Scenario: Debug payload enabled
- **WHEN** 项目启用原始 payload 保存
- **THEN** 系统保存加密对象并在 Trace 中记录内容引用、哈希、大小和保留期限

#### Scenario: Debug payload disabled
- **WHEN** 项目未启用原始 payload 保存
- **THEN** Trace 只保存元数据和摘要，不保存完整 prompt、工具参数或工具输出

### Requirement: Timeline access is tenant scoped
系统 SHALL 按 platform、tenant、project 和授权用户范围限制 Trace、审计和原始 payload 查询。

#### Scenario: Cross-tenant trace query
- **WHEN** 用户查询其他租户的 trace_id
- **THEN** 系统按资源不存在处理并不返回链路内容

### Requirement: Runtime events are normalized without full history ownership
系统 SHALL 通过 Runtime Adapter 接收可用的 Runtime 事件、Usage 和 provider references，并将其转换为平台 Trace；平台不要求供应商暴露或迁移全部私有上下文历史。

#### Scenario: Runtime provides only final usage
- **WHEN** Runtime 只返回最终结果和 Token Usage
- **THEN** 平台记录可获得的 Model Span 和 Usage，并标记缺失的内部事件

### Requirement: Runtime references remain auditable
系统 SHALL 在 Session、Run、Workspace、Model 和 Runtime Thread 等资源上保存 opaque references、引擎名称和创建时间，以支持后续排障和回溯。

#### Scenario: Resume with runtime reference
- **WHEN** 用户恢复一个已存在的 Runtime Session
- **THEN** 平台先校验租户和引擎归属，再把保存的 opaque reference 交给对应 Runtime Adapter

### Requirement: Observability records strategy and phase summaries
系统 SHALL 为 Run 记录实际回答策略、阶段状态、阶段时间、总耗时和可用 reasoning token 用量，并关联 EngineProvider、ModelRoute、Session 和 Trace。

#### Scenario: Strategy and phases are available
- **WHEN** Runtime 返回思考、工具或答复事件
- **THEN** Trace 查询返回关联 Run 的阶段、状态、秒级时间和非敏感策略摘要

#### Scenario: Provider does not report reasoning usage
- **WHEN** 引擎没有返回 reasoning token
- **THEN** Usage 标记为 unavailable 或 estimated，不伪造精确用量

### Requirement: Observability excludes raw reasoning and secrets
系统 SHALL 禁止将原始思考链、隐藏 Prompt、凭据、完整工具参数和完整工具返回写入普通 Trace、Usage 或审计 payload。

#### Scenario: Runtime emits private reasoning content
- **WHEN** 适配器收到供应商内部推理正文
- **THEN** 平台只保留阶段和稳定摘要，原始正文不进入 MySQL、对象索引、日志或工作台消息

#### Scenario: Tenant reads another tenant trace
- **WHEN** 用户请求其他租户的 Run/Trace/Usage
- **THEN** API 按租户授权拒绝或返回资源不存在，不泄露策略或用量内容

### Requirement: Real model runs expose non-sensitive execution evidence
系统 SHALL 为真实模型 Run 记录 execution mode、EngineProvider、ModelRoute、模型 ID、脱敏 provider request reference、策略摘要、阶段、秒级时间、耗时和 Usage 状态，并与 Session/Run/Trace 关联。

#### Scenario: Trace real model success
- **WHEN**真实 OpenAI-compatible ModelRoute 返回成功答复和 Usage
- **THEN** Trace 和 Usage 标记 NATIVE 执行并展示可获得的模型、请求引用、阶段和 token 状态

#### Scenario: Provider omits reasoning usage
- **WHEN**真实模型未返回 reasoning token
- **THEN** Usage 标记 `UNAVAILABLE` 或 `ESTIMATED`，不伪造精确值

#### Scenario: Secret and raw reasoning are excluded
- **WHEN**真实模型响应包含凭据、隐藏 Prompt 或内部推理正文
- **THEN** 消息、Trace、Usage、日志和工作台只保留安全摘要，不保存这些正文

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

### Requirement: MCP previews and approvals are correlated in the Run timeline
系统 SHALL 将 MCP 发现/调用、预览摘要、审批状态和批准动作结果关联到同一 Session、Run、Trace 与 ToolInvocation，并记录可审计的状态、耗时、错误类别和内容引用。

#### Scenario: Run pauses for approval
- **WHEN** Agent 生成受审批策略约束的写操作预览
- **THEN** Trace 显示预览 Tool Span、Approval 引用和 AWAITING_APPROVAL Run 状态，且普通索引不包含完整参数或预览正文

#### Scenario: Approved action completes
- **WHEN** Worker 消费一次性批准动作
- **THEN** Trace 追加带 Tool/Profile 版本、审批引用和结果状态的 Tool Span，并更新关联 Run

#### Scenario: MCP write result is uncertain
- **WHEN** 远端写操作可能已执行但没有可信响应
- **THEN** Trace 和 Run 显示 UNKNOWN，保存只读对账所需的受控引用，不暴露密钥或原始 payload
