# control-plane-persistence Specification

## Purpose

确保控制面资源在本地 MySQL 中可靠保存，并在服务重启、请求重试和 Worker 租约变化后维持租户隔离与可审计状态。

## Requirements

### Requirement: Control-plane resources persist across process restarts
系统 SHALL 将已创建的数字员工、不可变版本、Skill、Tool、ExecutionProfile、ModelRoute、Deployment、Conversation、Session、Run、Trace 和 Usage 记录持久化到 MySQL。

#### Scenario: Read resources after API restart
- **WHEN** API 在资源写入成功后重启并收到同一租户的查询
- **THEN** 系统返回重启前已提交的资源和状态

### Requirement: Capability bindings preserve immutable resource versions
系统 SHALL 持久化数字员工版本、Skill 版本、Tool 声明和 ExecutionProfile 之间的租户范围绑定及其顺序。

#### Scenario: Resolve a published employee composition after restart
- **WHEN** API 在员工版本和 Skill/Tool 绑定提交后重启
- **THEN** 系统按原顺序恢复同一组已发布资源版本，不将绑定解析到较新的草稿版本

### Requirement: Persistent queries are tenant scoped
系统 SHALL 使用认证上下文中的 platform_id 和 tenant_id 限定每次控制面资源读取和写入。

#### Scenario: Cross-tenant resource lookup
- **WHEN** 用户使用自己的身份查询其他租户的资源 ID
- **THEN** 系统按资源不存在处理且不泄露资源是否存在

### Requirement: Schema migrations are explicit and ordered
系统 SHALL 通过显式部署迁移按版本顺序更新 MySQL schema，应用启动不得自动应用迁移。

#### Scenario: Start against an unmigrated database
- **WHEN** 应用连接的数据库缺少所需 schema version
- **THEN** 应用报告明确的 schema 不匹配错误且不创建或修改数据库对象

### Requirement: New schema objects have Chinese descriptions
本 Change 新增或变更的 MySQL 表和字段 SHALL 在数据库元数据中提供准确的中文 COMMENT 描述。

#### Scenario: Inspect migrated schema comments
- **WHEN** migration 在 MySQL 8.4 成功执行
- **THEN** information_schema 中本 Change 新增或变更的每张表和每个字段都能查询到非空中文 COMMENT

### Requirement: Run submission is idempotent
系统 SHALL 在租户范围内按幂等键和请求摘要识别 Run 重试。

#### Scenario: Retry a Run submission
- **WHEN** 相同租户使用相同幂等键和相同请求内容重试
- **THEN** 系统返回原 Run 且不创建第二个 Run 或重复执行

#### Scenario: Reuse a key with changed content
- **WHEN** 相同租户复用幂等键但请求摘要发生变化
- **THEN** 系统返回稳定的幂等冲突且保留原 Run

#### Scenario: Duplicate an in-memory Run while its outcome is uncertain
- **WHEN** Fake/InMemory Runtime 请求仍在执行或结果已标记为 UNKNOWN 时，相同租户、Session、幂等键和请求内容再次提交
- **THEN** 运行中立即返回同一个 RUNNING Run；结果 UNKNOWN 时返回同一个 UNKNOWN Run，不等待 Runtime 或再次调用 Runtime；同键不同摘要立即返回幂等冲突

#### Scenario: Replay an existing Run after its Deployment is disabled
- **WHEN** 原 Run 已提交，其关联 Deployment 已下线，且调用者在同一平台、租户和 Session 使用相同幂等键及请求摘要重试
- **THEN** 返回原 Run（相同 `run_id`）且不重复运行；同键摘要不一致返回 `IDEMPOTENCY_CONFLICT`，没有匹配历史 Run 的新请求返回 `DEPLOYMENT_DISABLED`（409）

### Requirement: Stale workers cannot change persistent run state
系统 SHALL 使用单调递增的 fencing token 限制 Worker 对 Session 和 Run 持久状态的更新。

#### Scenario: Worker writes with an expired lease
- **WHEN** 较旧 Worker 使用已失效的 fencing token 更新心跳、事件或最终结果
- **THEN** 系统拒绝该写入且不覆盖较新 Worker 已保存的状态

### Requirement: Related run state commits atomically
系统 SHALL 将 Run 状态、版本快照、Trace/Usage 索引和结果引用按声明的事务边界提交，避免部分成功状态对查询可见。

#### Scenario: Persistence transaction rolls back
- **WHEN** 保存 Run 完成状态时任一必须写入的数据库操作失败
- **THEN** 系统回滚该事务且查询不到伪造的成功状态

### Requirement: Unknown runtime outcome remains explicit
系统 SHALL 在无法确认 Runtime 是否完成时将 Run 保留为 UNKNOWN 或等价不确定状态，不自动重新提交可能有副作用的请求。

#### Scenario: Worker disappears during execution
- **WHEN** Worker lease 过期且没有可验证的 Runtime 完成结果
- **THEN** 系统记录 UNKNOWN 并允许恢复流程处理，但不得自动创建重复 Runtime 执行

### Requirement: Scoped EngineProfile defaults persist and resolve after restart

系统 SHALL 将用户、租户和平台默认 ExecutionProfile 绑定持久化到既有 `execution_profile_bindings`，并在进程重启后按作用域读取相同绑定。

#### Scenario: Persist a user default
- **WHEN** 用户设置自己的 ACTIVE ExecutionProfile 默认并重启 API
- **THEN** 系统恢复相同的 user-scope binding 和精确 Profile 版本

#### Scenario: Persist a tenant default
- **WHEN** 租户管理员设置租户 ACTIVE ExecutionProfile 默认并重启 API
- **THEN** 系统恢复相同的 tenant-scope binding，且该值只影响对应租户

#### Scenario: Resolve defaults with the existing scope key
- **WHEN** 系统查询一个 Session 的默认 Profile
- **THEN** 它使用现有 `(platform_id, tenant_id, scope_type, scope_id)` 唯一作用域键，不创建重复绑定表或跨租户默认引用

#### Scenario: Binding references a profile from another tenant
- **WHEN** 持久化 binding 引用当前租户无权使用的 Profile
- **THEN** Repository 通过租户复合键拒绝写入且不改变已有默认绑定

### Requirement: Scoped ModelRoute defaults persist independently

系统 SHALL 使用租户隔离的 `model_route_bindings` 持久化用户、租户和平台范围的默认 ModelRoute，不与 EngineProfile 默认绑定混为同一值。

#### Scenario: Persist personal and tenant routes across restart
- **WHEN** 用户设置个人 ModelRoute 默认且管理员设置租户 ModelRoute 默认后 API 重启
- **THEN** 系统恢复各自的作用域绑定和精确 route_id，不相互覆盖

#### Scenario: Enforce one route binding per scope
- **WHEN** 同一 platform/tenant/scope 再次更新 ModelRoute 默认
- **THEN** 系统更新该作用域的单一绑定并记录审计，不创建重复的 active default 行

#### Scenario: Reject cross-tenant route binding
- **WHEN** Repository 保存不属于当前 platform/tenant 或未经授权的 route_id
- **THEN** 数据库复合外键或应用授权校验拒绝事务，原默认绑定保持不变

#### Scenario: Verify ModelRoute binding comments
- **WHEN** V009 在 MySQL 8.4 应用成功
- **THEN** `information_schema.TABLES` 与 `information_schema.COLUMNS` 返回 `model_route_bindings` 表和每个字段的非空中文 COMMENT

### Requirement: New ExecutionProfiles do not require a model alias

系统 SHALL 将 `execution_profiles.model_alias` 改为可空的历史兼容字段；新 ModelRoute 由独立绑定持久化，Worker 未消费的 Workspace/Sandbox/审批字段只为历史读取保留且 API 拒绝新非空值。

#### Scenario: Persist a profile without a model alias
- **WHEN** V009 后管理员创建只指定 EngineProvider 的 ExecutionProfile
- **THEN** Repository 保存空 `model_alias`，新 Session 从独立 ModelRoute 解析模型；旧 Profile alias 值保持原样

#### Scenario: Reject a Profile with worker-unwired environment fields
- **WHEN** 管理员创建、更新或发布包含 Workspace、Sandbox 或非 `none` 附加审批策略的 Profile
- **THEN** API 返回 `ENGINE_CAPABILITY_UNSUPPORTED` 且不发布或改写 Profile；历史草稿需先清除这些字段

#### Scenario: Verify the altered schema comment
- **WHEN** V009 在 MySQL 8.4 执行成功
- **THEN** `information_schema.COLUMNS` 显示 `execution_profiles.model_alias` 可空且 COMMENT 为 `历史兼容模型别名；新 Session 模型由独立 ModelRoute 或运行时默认解析`

### Requirement: Deployment runtime configuration revisions persist immutably

系统 SHALL 以平台、租户、Deployment 和递增修订持久化运行配置；每个修订固定精确 Profile、ModelRoute 和历史兼容 Workspace/Sandbox/审批字段，不能被后续配置覆盖。Worker 未接通的字段只为迁移兼容保留，API 不得接受新的非空覆盖并使其看似生效。

#### Scenario: Persist a configuration revision across restart
- **WHEN** 接收租户保存 Deployment 运行配置修订并重启 API
- **THEN** 系统恢复相同修订、资源引用、创建者和当前 Deployment 配置指针

#### Scenario: Existing deployments are migrated
- **WHEN** V009 前向迁移处理现有 ACTIVE/DISABLED Deployment
- **THEN** 系统以其原固定员工版本的现有运行配置创建修订 1 并关联 Deployment；可由当前 Worker 消费的 EngineProfile/ModelRoute 保持原行为

#### Scenario: Backfilled ModelRoute snapshot is readable by the new resolver
- **WHEN** V009 为历史 Deployment 回填 ModelRoute 快照
- **THEN** JSON 字段符合当前 ModelRouteSnapshot 契约，保留精确租户、连接/路由版本和受控 SecretRef；从回填 Deployment 创建的新 Session 可恢复同一快照

#### Scenario: Do not silently apply an unsupported historical override
- **WHEN** 历史 Deployment 的 Workspace/Sandbox/附加审批值与精确 Profile 不一致或不能由当前 Worker 执行
- **THEN** Session 创建在 Runtime 出站前返回 `ENGINE_CAPABILITY_UNSUPPORTED`，不忽略字段后继续运行

#### Scenario: New Deployment has no configuration
- **WHEN** 系统创建没有可复制本地配置的 Deployment
- **THEN** Deployment 保存为 `PENDING_CONFIGURATION` 且当前配置修订为空；状态不能伪装为可执行

#### Scenario: Runtime configuration uses composite tenant references
- **WHEN** 系统保存配置修订
- **THEN** 数据库使用 platform_id、tenant_id、deployment_id、config_version 复合键，并通过租户复合外键拒绝跨租户 Profile/Route/Workspace/Sandbox 引用

#### Scenario: Concurrent revision writes
- **WHEN** 两个事务使用同一当前修订写入配置
- **THEN** 数据库事务和期望修订校验只允许一个新修订提交，不产生重复编号或悬空 Deployment 指针

#### Scenario: Inspect schema comments
- **WHEN** V009 在 MySQL 8.4 成功执行
- **THEN** `information_schema.TABLES` 与 `information_schema.COLUMNS` 能查询新增配置表、变更表和每个新增/变更字段的非空中文 COMMENT

### Requirement: Runtime strategy snapshots persist immutably
系统 SHALL 将 Session 和 Run 使用的回答策略及配置来源持久化为不可变快照，并确保历史 Run 可在服务重启后恢复。

#### Scenario: Restart after creating a strategy snapshot
- **WHEN** Session/Run 已保存回答策略后 API 或 Worker 重启
- **THEN** 系统恢复相同策略、来源、配置版本和 Engine/Model 引用

#### Scenario: Deployment strategy changes after a Run is queued
- **WHEN** 管理员在 Run 入队后保存新的回答策略
- **THEN** 已入队 Run 继续使用原策略，新策略只影响之后创建的 Session/Run

#### Scenario: Strategy references unsupported capability
- **WHEN** 持久化前校验发现策略超出 EngineProvider/ModelRoute capability
- **THEN** 事务拒绝保存新的可执行 Session/Run，不留下伪成功快照

### Requirement: Strategy snapshots remain tenant scoped and idempotent
系统 SHALL 按 platform、tenant、Session、Run 和幂等键隔离回答策略快照，并在重复提交时返回原快照而不重复执行。

#### Scenario: Retry the same strategy-bearing turn
- **WHEN** 同租户使用相同幂等键、请求摘要和回答策略重试
- **THEN** 系统返回原 Message/Run/Snapshot，不创建第二次 Runtime 调用

#### Scenario: Reuse a key with a changed strategy
- **WHEN** 同幂等键的回答策略或请求摘要发生变化
- **THEN** 系统返回幂等冲突，原快照保持不变

#### Scenario: Cross-tenant strategy lookup
- **WHEN** 用户查询其他租户的 Session/Run 策略快照
- **THEN** Repository 拒绝读取且不泄露策略详情

### Requirement: New workbench runs persist their authenticated submitter
系统 SHALL 在新建工作台 Run 时持久化认证上下文中的提交者用户标识，并以该标识核验关联写操作审批；不得从请求体读取授权身份。

#### Scenario: Run submitter returns to approve a preview
- **WHEN** 创建该 Run 的同租户用户确认绑定的预览
- **THEN** Approval 记录的 requested_by 与 Run 持久化的提交者一致并允许继续审批状态迁移

#### Scenario: A different user tries to approve the Run
- **WHEN** 同租户其他用户确认该 Run 的预览
- **THEN** 系统拒绝确认且不排队或执行写操作

### Requirement: Runs persist the approval waiting state
系统 SHALL 持久化 AWAITING_APPROVAL Run 状态，并仅在预览绑定的写操作获批且结果确定后完成该 Run。

#### Scenario: Run waits for user approval
- **WHEN** Agent 生成受策略要求的写操作预览
- **THEN** 系统持久化审批引用并将 Run 转为 AWAITING_APPROVAL，且不发送写请求

#### Scenario: Approval is rejected or expires
- **WHEN** 用户拒绝审批或审批超过有效期
- **THEN** 审批记录保存 REJECTED 或 EXPIRED，Run 以明确的取消结果关闭，且不调用写工具

### Requirement: Approval actions are durable and single-use
系统 SHALL 将一次审批绑定到一个 Run、ToolInvocation、精确 Tool/Profile 版本、参数摘要和预览摘要，并记录 Run 提交者及批准人；仅同一租户的 Run 提交者可以批准，批准动作以原子状态迁移最多消费一次。

#### Scenario: Two workers claim the same approval
- **WHEN** 多个 Worker 并发领取同一已批准动作
- **THEN** 只有一个有效租约持有者能消费授权并向 MCP 发送该写请求

#### Scenario: Approval confirmation is retried
- **WHEN** 用户对同一审批重复提交相同的幂等确认
- **THEN** 系统返回现有审批/动作状态且不创建第二次远端写操作

#### Scenario: Approval is requested by a different user
- **WHEN** 与 Run 提交者不同的同租户用户确认该审批
- **THEN** 系统拒绝批准且保持审批未执行

### Requirement: Approval workers are protected by leases and fencing
系统 SHALL 为批准动作记录 Worker 租约和单调递增 fencing token，并在状态提交时校验当前 token。

#### Scenario: Stale approval worker reports a result
- **WHEN** Worker 使用过期 token 报告批准动作结果
- **THEN** 系统拒绝其更新且保留当前动作状态

#### Scenario: Remote write outcome cannot be established
- **WHEN** 远端可能已执行批准写请求但 Worker 未取得可信响应
- **THEN** 系统持久化 UNKNOWN 并阻止自动重放该动作

### Requirement: Run cancellation is persisted and fenced
系统 SHALL 持久化 QUEUED/STARTING/RUNNING Run 的取消状态；只有当前 Worker 的有效 fencing token 可以完成取消或写入 UNKNOWN。

#### Scenario: A queued Run is cancelled before claim
- **WHEN** Run 提交者取消 QUEUED Run
- **THEN** Run 直接转为 CANCELLED，后续 Worker claim 不会领取它

#### Scenario: A running Run cancellation is uncertain
- **WHEN** Runtime 取消后无法证明执行已停止或租约已失效
- **THEN** Run 转为 UNKNOWN、fencing token 递增且不再自动执行

### Requirement: A Session Home has at most one active Harness Run
系统 SHALL 以平台和租户范围为每个 Session Home 保存一个持久运行租约；Run Worker 必须在同一事务获得 Run claim 和 Session lease，且只有当前 Worker/token 可续租或释放该 lease。

#### Scenario: Different workers claim Runs for the same Session
- **WHEN** 多个 Worker 并发领取绑定同一 Session 的 QUEUED Run
- **THEN** 最多一个 Run 持有 ACTIVE Session lease，其余 Run 保持 QUEUED，不能打开同一个 Harness Home

#### Scenario: A known Run result releases the Session Home
- **WHEN** 当前 lease 持有者证明 Harness 已关闭并持久化 SUCCEEDED、FAILED 或 CANCELLED
- **THEN** 完成 Run 的同一事务释放 Session lease，允许后续 Run 使用该 Session Home

#### Scenario: A Run lease expires with an uncertain Harness process
- **WHEN** Run Worker lease 到期，无法证明旧 Harness/MCP 子进程已停止
- **THEN** Run 转 UNKNOWN，Session lease 变为 QUARANTINED，Session 转 INTERRUPTED；新 Run 不能复用该 Home 或自动重试
