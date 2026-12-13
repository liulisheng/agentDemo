# platform-api Specification

## Purpose

为管理端和未来前端提供稳定的 HTTP 控制面，使平台资源能够按平台、租户、用户范围进行配置、发布、部署和查询。

## Requirements

### Requirement: Management API exposes platform resources
系统 SHALL 通过版本化 HTTP API 管理数字员工、技能、工具、执行配置、模型路由、部署、Conversation、Session、Run 和审计资源。

#### Scenario: List tenant resources
- **WHEN** 已认证用户查询当前租户的数字员工
- **THEN** API 只返回该用户有权访问的当前 platform_id 和 tenant_id 范围内资源

#### Scenario: Unknown resource
- **WHEN** 用户请求不存在或不属于当前租户的资源
- **THEN** API 返回统一的 not found 结果，不泄露资源是否存在于其他租户

### Requirement: API uses explicit authorization context
系统 SHALL 从已验证身份或 IdentityProvider 生成 platform、tenant、user 和授权上下文，不信任请求体中的身份字段作为授权依据。

#### Scenario: Body attempts to switch tenant
- **WHEN** 请求体携带与认证上下文不同的 tenant_id
- **THEN** API 拒绝请求并记录脱敏授权事件

#### Scenario: Fake identity context
- **WHEN** 当前环境启用 Fake IdentityProvider
- **THEN** API 使用 Fake 数据生成与生产相同结构的授权上下文

### Requirement: API errors are stable and actionable
系统 SHALL 对参数错误、未认证、无权限、资源冲突、依赖未发布和执行能力不可用返回稳定错误类别及可关联的 request_id。

#### Scenario: Publish dependency failure
- **WHEN** 发布请求引用不存在或未发布的 Skill 或 Tool
- **THEN** API 返回 dependency validation error，并列出可安全展示的缺失引用

### Requirement: Mutating operations are idempotent where applicable
系统 SHALL 对创建 Run、接收外部消息、发布版本和渠道投递等可能重试的操作支持显式幂等键。

#### Scenario: Retry with same payload
- **WHEN** 客户端使用相同幂等键和相同请求摘要重试
- **THEN** API 返回原操作结果且不创建重复资源或重复执行

#### Scenario: Reuse key with changed payload
- **WHEN** 相同幂等键对应不同请求摘要
- **THEN** API 返回 idempotency conflict 并拒绝第二次操作

### Requirement: User and tenant can manage scoped runtime defaults

系统 SHALL 提供作用域化 ExecutionProfile 默认值 API；profile 解析结果包括来源范围，且只接受认证上下文可授权的 Profile。

#### Scenario: Read effective profile default
- **WHEN** 用户请求当前运行默认值
- **THEN** API 按用户、租户、平台/系统顺序返回第一个 ACTIVE Profile 及解析来源，不返回凭据明文

#### Scenario: User changes personal default
- **WHEN** 用户为自己的作用域提交租户授权的 ACTIVE ExecutionProfile
- **THEN** API 保存用户默认绑定并记录审计；该默认只影响之后由该用户创建的 Session

#### Scenario: Tenant administrator changes tenant default
- **WHEN** 租户管理员提交本租户授权的 ACTIVE ExecutionProfile 作为租户默认
- **THEN** API 保存租户默认绑定并记录审计；没有用户默认的后续 Session 使用此配置

#### Scenario: Member tries to change tenant default
- **WHEN** 普通成员提交租户级默认值更新
- **THEN** API 返回 403 且不修改任何作用域绑定

#### Scenario: Binding points to unauthorized profile
- **WHEN** 请求绑定其他租户、未授权、已停用或不存在的 ExecutionProfile
- **THEN** API 拒绝更新，按 404/依赖错误处理且不泄露跨租户资源信息

#### Scenario: No effective profile exists
- **WHEN** 用户创建 Session 时 Deployment 为 `INHERIT` 且所有允许的作用域均无 ACTIVE 默认
- **THEN** API 返回 `RUNTIME_CONFIGURATION_REQUIRED`（409），不创建 Session、Conversation 消息或 Run

### Requirement: ModelRoute defaults are managed independently from EngineProfile

系统 SHALL 为用户和租户分别提供 ModelRoute 默认绑定 API；更新 Route 默认不得隐式修改 ExecutionProfile 默认。

#### Scenario: User changes personal ModelRoute default
- **WHEN** 用户为自己的作用域绑定一个 ACTIVE 且当前租户授权的 ModelRoute
- **THEN** API 只更新该用户的 `model_route_bindings`，不修改用户 EngineProfile 绑定或租户默认

#### Scenario: Tenant administrator changes tenant ModelRoute default
- **WHEN** 租户管理员为当前租户设置 ModelRoute 默认
- **THEN** API 保存租户级 Route 绑定并记录审计，没有个人 Route 默认的新 Session 才继承该值

#### Scenario: Member attempts to change tenant ModelRoute default
- **WHEN** 普通成员提交租户级 ModelRoute 默认修改
- **THEN** API 返回 403 且保留原绑定

#### Scenario: Route default belongs to another tenant
- **WHEN** 请求绑定其他租户未授权的 ModelRoute
- **THEN** API 按资源不存在/未授权拒绝，不泄露连接或 SecretRef

#### Scenario: Resolved Route is incompatible with the selected engine
- **WHEN** Session 创建时解析出的默认 ModelRoute 不受当前 EngineProvider 支持
- **THEN** API 返回 `ENGINE_MODEL_INCOMPATIBLE` 且不创建 Session 或 Run

### Requirement: Deployment runtime configuration is tenant managed

系统 SHALL 提供 Deployment 运行配置读取和版本化保存接口；保存接口只接受认证租户可使用的运行资源，并且不得返回凭据明文。

#### Scenario: Read current Deployment configuration
- **WHEN** 已授权用户读取当前租户 Deployment 的运行配置
- **THEN** API 返回当前修订、Profile/Route/Workspace/Sandbox 的精确资源引用及配置状态，不返回 Secret 值

#### Scenario: Save first valid runtime configuration
- **WHEN** 租户管理员为 `PENDING_CONFIGURATION` Deployment 提交有效配置和当前修订期望值
- **THEN** API 创建配置修订 1、写入审计并将 Deployment 置为 `ACTIVE`

#### Scenario: Update an active Deployment configuration
- **WHEN** 租户管理员以匹配的当前修订提交有效更新
- **THEN** API 原子创建下一不可变修订、更新 Deployment 当前修订指针并写入审计

#### Scenario: Member attempts to change configuration
- **WHEN** 无配置管理权限的租户成员提交运行配置变更
- **THEN** API 返回 403，且不创建修订或改变 Deployment 状态

#### Scenario: Configuration references another tenant
- **WHEN** 请求引用其他租户或无平台授权的 Profile、ModelRoute、Workspace 或 Sandbox
- **THEN** API 返回统一的资源不存在/未授权错误且不泄露跨租户资源信息

#### Scenario: Runtime resource is inactive or incompatible
- **WHEN** 请求引用已撤销、未发布或当前租户无权使用的运行资源
- **THEN** API 拒绝保存并返回可安全展示的依赖校验错误，Deployment 保持原配置

#### Scenario: Save independent engine and model values
- **WHEN** 管理员分别提交有效的 ExecutionProfile 和 ModelRoute，即使当前组合可能不兼容
- **THEN** API 保留两项独立选择，不自动替换 ModelRoute；Session 创建时验证组合，不兼容则拒绝启动

#### Scenario: Reject Deployment environment overrides not consumed by Worker
- **WHEN** 管理员提交非空 Deployment Workspace/Sandbox 覆盖或附加 `require_approval_for` 策略
- **THEN** API 返回 `ENGINE_CAPABILITY_UNSUPPORTED`（409），不创建运行配置修订；历史迁移字段只有在与固定 ExecutionProfile 一致时才允许创建 Session

#### Scenario: Concurrent configuration update
- **WHEN** 两个管理员基于同一旧修订并发保存
- **THEN** 只有一个保存成功，另一个收到稳定的配置修订冲突且不能覆盖新修订

### Requirement: Team turn accepts an explicit plan intent
系统 SHALL 允许团队 turn 显式声明由 Router 规划或按用户方案执行；缺省值保持现有 Router 规划与 TeamVersion 审批策略兼容。

#### Scenario: Submit a Router planning request
- **WHEN** 客户端省略计划意图或提交 `ROUTER_PROPOSE`
- **THEN** API 按既有行为排队 Router Run，幂等键绑定用户消息和计划意图

#### Scenario: Submit an explicitly approved user plan
- **WHEN** 有团队操作权限的用户提交 `USER_PLAN_EXECUTE` 与方案正文
- **THEN** API 将意图和正文一起持久化/排队给固定 Router，Worker 只在计划校验通过后自动启动 READY 节点
- **AND** API 记录可审计的用户直接执行意图，不允许客户端绕过租户、成员、能力、DAG 或工具策略校验

#### Scenario: Reuse idempotency key with a different plan intent
- **WHEN** 客户端复用相同幂等键但正文或计划意图不同
- **THEN** API 返回 `IDEMPOTENCY_CONFLICT`，不创建第二个 OrchestrationRun 或重复启动任务

#### Scenario: Unauthorized user requests a team plan
- **WHEN** 没有团队操作权限的用户提交任一团队计划意图
- **THEN** API 返回 403，不创建消息、Router Run 或 OrchestrationRun

### Requirement: Unconfigured Deployment rejects new execution

系统 SHALL 在新建 Session 或 Run 前验证 Deployment 为 `ACTIVE` 且拥有当前运行配置修订；缺配置时不得创建部分 Message、Session 或 Run。

#### Scenario: Create a Session for a pending Deployment
- **WHEN** 调用方为 `PENDING_CONFIGURATION` Deployment 创建 Session
- **THEN** API 返回 `RUNTIME_CONFIGURATION_REQUIRED`（409），且不创建 Session

#### Scenario: Submit a Run through an existing pinned Session
- **WHEN** 调用方从已固定运行配置修订的有效 Session 提交 Run
- **THEN** API 使用该 Session 的配置修订创建 RunSnapshot，不读取 Deployment 后续“最新”配置覆盖既有 Session

### Requirement: ModelRoute lifecycle API enforces version and reference boundaries

系统 SHALL 提供经认证租户上下文校验的 ModelRoute 创建、更新和逻辑删除接口；更新需比较期望版本，删除需原子检查可运行引用并审计，响应不得包含凭据明文。

#### Scenario: Update a route at the current version
- **WHEN** 当前租户管理员提交带匹配 `expected_route_version` 的有效路由更新
- **THEN** API 保存路由并返回递增后的 `route_version`，已固定的 RunSnapshot 不变

#### Scenario: Update with a stale route version
- **WHEN** 请求基于过期 `expected_route_version` 更新路由
- **THEN** API 返回 `MODEL_ROUTE_VERSION_CONFLICT`（409），且不覆盖最新路由

#### Scenario: Delete an unreferenced route
- **WHEN** 当前租户管理员删除未被可运行配置引用的路由
- **THEN** API 原子将路由状态改为 `REVOKED`、写入一次审计并返回保留的路由摘要，不执行物理删除

#### Scenario: Delete a referenced route
- **WHEN** 路由仍被作用域默认、当前 Deployment 修订或可供新 Session 使用的已发布 Profile 历史字段引用
- **THEN** API 返回 `MODEL_ROUTE_IN_USE`（409）及同租户内可安全展示的依赖摘要，不改变路由或引用

#### Scenario: Delete an already revoked route
- **WHEN** 管理员重复删除已撤销的路由
- **THEN** API 返回当前 `REVOKED` 状态，不重复递增版本或写入删除审计

#### Scenario: Member or cross-tenant deletion
- **WHEN** 普通成员删除路由，或请求引用另一个租户的 route ID
- **THEN** API 分别返回 403 或统一 404，不泄露跨租户资源与依赖信息

#### Scenario: Revoke races with a new runtime binding
- **WHEN** 路由删除与默认值或 Deployment 绑定并发提交
- **THEN** 路由行锁及同一事务使操作串行化；只能一个操作成功，另一个得到 `MODEL_ROUTE_IN_USE` 或稳定的配置冲突

### Requirement: Runtime configuration APIs expose typed answer strategy
系统 SHALL 通过默认运行环境和 Deployment 运行配置 API 读写受白名单约束的回答策略字段，并按当前认证租户和作用域返回来源。

#### Scenario: Save a valid strategy revision
- **WHEN** 管理员提交有效的思考模式、推理强度、预算、答复详细程度、输出/工具/超时限制和期望配置版本
- **THEN** API 创建下一不可变修订并返回策略摘要、配置版本和来源，不返回凭据明文

#### Scenario: Reject unknown strategy fields
- **WHEN** 请求包含未在 RuntimeOptions 白名单中的字段或非法范围
- **THEN** API 返回稳定参数错误，不修改已有修订

#### Scenario: Concurrent strategy update
- **WHEN** 管理员使用过期 `expected_config_version` 保存策略
- **THEN** API 返回配置修订冲突，保留当前修订和当前 Deployment 指针

### Requirement: Session and Run APIs return fixed strategy snapshots
系统 SHALL 在 Session 和 RunSnapshot 响应中返回实际生效的回答策略、来源和配置修订，且后续默认值变化不改变历史快照。

#### Scenario: Create a Session with deep thinking
- **WHEN** Session 创建请求解析出兼容的深度思考策略
- **THEN** API 返回固定策略和来源；后续 Run 使用同一 Session 策略

#### Scenario: Submit a per-run strategy override
- **WHEN** 工作台提交允许范围内的本轮回答策略覆盖
- **THEN** API 将覆盖写入该 RunSnapshot，不修改 Session 或 Deployment 默认

#### Scenario: Strategy is incompatible
- **WHEN** Session 或 Run 的策略与 EngineProvider/ModelRoute 不兼容
- **THEN** API 在 Runtime 出站前返回能力错误，不创建伪成功 Run

### Requirement: Strategy panel context is returned as one auditable view
系统 SHALL 提供策略面板所需的组合视图，包含 Deployment 修订、有效 RuntimeOptions、每个字段来源、EngineProvider capability、ModelRoute 摘要和新 Session 可用性；读取和保存均按认证 platform、tenant、user 上下文执行。

#### Scenario: Read panel context
- **WHEN** 已授权用户打开当前租户的运行策略面板
- **THEN** API 返回当前修订、有效策略、字段来源、能力摘要和不兼容原因，不返回 Secret 明文

#### Scenario: Save with stale revision
- **WHEN** 管理员使用过期 `expected_config_version` 保存策略
- **THEN** API 返回 `RUNTIME_CONFIG_REVISION_CONFLICT`，不覆盖其他管理员的新修订

#### Scenario: Cross-tenant panel request
- **WHEN** 用户使用其他租户的 Deployment 或 ModelRoute 标识读取/保存面板
- **THEN** API 按资源不存在或授权拒绝处理，不泄露资源存在性

### Requirement: Real model session launch uses the saved strategy snapshot
系统 SHALL 允许策略面板在保存成功后请求新 Conversation/Session，并只使用服务端解析的 EngineProfile、ModelRoute、RuntimeOptions 和配置修订创建 Run。

#### Scenario: Launch a new session from panel
- **WHEN** 管理员点击“保存并新建对话”且策略和 ModelRoute 均兼容
- **THEN** API 创建带固定策略快照的 Session/Conversation，并返回可提交 turn 的上下文

#### Scenario: Existing conversation remains pinned
- **WHEN** 用户在策略修订后继续发送旧 Conversation 消息
- **THEN** API 继续使用旧 Session/RunSnapshot，不将新策略静默注入旧对话

### Requirement: Conversation creation declares its mode

系统 SHALL 在 Conversation 创建 API 中要求或推导 `conversation_mode`，并对 `SINGLE_AGENT` 与 `TEAM` 分别校验数字员工绑定或已发布 TeamVersion。

#### Scenario: Create a single-agent conversation
- **WHEN** 用户提交 `SINGLE_AGENT` 和一个租户内 ACTIVE 数字员工
- **THEN** API 创建单员工 Conversation/Session，并返回固定运行配置摘要

#### Scenario: Create a team conversation
- **WHEN** 用户提交 `TEAM` 和有权访问的已发布 TeamVersion
- **THEN** API 创建团队 Conversation、成员 AgentBinding 和团队运行上下文

#### Scenario: Invalid team version
- **WHEN** 请求引用草稿、已撤销或其他租户的 TeamVersion
- **THEN** API 返回统一的 not found 或 dependency error，不创建 Conversation、Session 或消息

### Requirement: Team and orchestration APIs are tenant-scoped

系统 SHALL 提供 Team、TeamVersion、Worker Pool、OrchestrationRun、Task、Activity、Event、Artifact 和 Delivery 查询/控制 API，并始终使用认证 platform、tenant、user 和参与关系进行授权。

#### Scenario: List team activity
- **WHEN** 用户查询自己有权访问的 Conversation 团队活动
- **THEN** API 返回成员当前任务、状态、EngineProvider、Worker Pool、已运行时长和最近事件

#### Scenario: Cross-tenant orchestration request
- **WHEN** 用户使用其他租户的 orchestration_id 查询任务或事件
- **THEN** API 返回统一的 not found，不泄露其他租户资源存在性

### Requirement: Orchestration mutations are idempotent

系统 SHALL 对创建 OrchestrationRun、确认计划、创建 TaskAttempt、重试任务、取消编排和 ArtifactDelivery 支持显式幂等键或稳定资源冲突语义。

#### Scenario: Retry orchestration creation
- **WHEN** 客户端使用相同幂等键和相同请求摘要重复提交团队任务
- **THEN** API 返回原 OrchestrationRun、用户消息和计划结果，不创建重复父运行

#### Scenario: Reuse idempotency key with changed input
- **WHEN** 相同幂等键提交不同的用户需求或团队版本
- **THEN** API 返回 `IDEMPOTENCY_CONFLICT`，不修改已有编排

### Requirement: API exposes mode-compatible workbench context

系统 SHALL 提供工作台上下文查询，单员工模式返回当前数字员工和运行配置，团队模式返回当前团队、成员、配置、Worker Pool、任务和产出物摘要。

#### Scenario: Read single-agent context
- **WHEN** 用户打开 `SINGLE_AGENT` Conversation 工作台
- **THEN** API 返回单 Session/Run、EngineProvider、ModelRoute、策略快照和审批摘要，不返回团队任务面板

#### Scenario: Read team context
- **WHEN** 用户打开 `TEAM` Conversation 工作台
- **THEN** API 返回 TeamVersion、成员能力、Worker Pool、Orchestration 状态、任务队列、成员活动和产出物摘要

### Requirement: Continue-as-team preserves source conversation

系统 SHALL 提供 `POST /api/v1/conversations/{conversation_id}/continue-as-team`，只允许从 `SINGLE_AGENT` Conversation 创建新的 TEAM Conversation。

#### Scenario: Create team continuation
- **WHEN** 用户选择已发布 TeamVersion 并提交 continue-as-team 请求
- **THEN** API 返回新 `conversation_id`、`source_conversation_id` 和复制的任务摘要，不修改源 Conversation 的 Session/Run

#### Scenario: Continue-as-team from team conversation
- **WHEN** 用户从已有 TEAM Conversation 再次调用 continue-as-team
- **THEN** API 返回稳定的 invalid state 错误，不创建嵌套 Conversation

### Requirement: Existing single-agent APIs remain compatible

系统 SHALL 继续支持现有单员工 `POST /conversations/{id}/turns`、消息、Run、Trace、取消和策略快照接口；对 `TEAM` Conversation 的单员工 turn 请求返回可定位的模式错误。

#### Scenario: Existing single-agent turn
- **WHEN** 客户端向 `SINGLE_AGENT` Conversation 提交 turn
- **THEN** API 按既有幂等语义创建固定 Session 的单个 Run，并返回兼容字段

#### Scenario: Single-agent endpoint used for team
- **WHEN** 客户端向 `TEAM` Conversation 调用单员工 turn 接口
- **THEN** API 返回 `CONVERSATION_MODE_MISMATCH`，提示使用团队编排提交接口，不创建孤立 Run

### Requirement: Team messages are planned by the bound Router Agent

系统 SHALL 通过 `POST /api/v1/conversations/{conversation_id}/team-turns` 将用户消息交给该 Conversation 固定 TeamVersion 的 Router Session，并只接受满足成员范围、能力、DAG 和租户校验的任务计划。MySQL 模式必须先返回 PLANNING 状态并将 Router Run 排入受信 Run Worker 队列；计划终态由 Activity 查询恢复。

#### Scenario: Router creates a valid plan
- **WHEN** 用户向已绑定的 TEAM Conversation 提交文本和幂等键
- **THEN** API 持久化用户原文，并原子保存 Router QUEUED Run 与隐藏输入对象，立即返回 `PLANNING`
- **AND** Run Worker 使用自身 SecretRef 执行；后续 Activity 查询验证 Worker 的结果后持久化 Router 摘要、Task DAG，并按计划审批策略返回 `AWAITING_PLAN_APPROVAL` 或 `READY`

#### Scenario: Router returns invalid or unsupported plan
- **WHEN** Router 输出非 JSON 任务计划、循环依赖、未知成员或不支持的能力
- **THEN** API 返回稳定的 `PLAN_INVALID`/`TASK_GRAPH_CYCLE`/`ENGINE_CAPABILITY_UNSUPPORTED` 错误，不派发子 Run

#### Scenario: Replay a team turn after process restart
- **WHEN** 同一租户和 Conversation 以相同幂等键重放相同消息
- **THEN** API 返回已有 Orchestration 和计划，不重复运行 Router 或创建第二组任务

#### Scenario: Runtime credentials are isolated to Worker
- **WHEN** API 接收团队 Router 或成员 Task 请求
- **THEN** API 仅存储 QUEUED Run 与对象引用，不调用需要 SecretRef 的 Runtime
- **AND** 只有持有有效租户 Worker lease 的 Run Worker 执行 Runtime，API 轮询后按 Run 终态更新 Task

### Requirement: Mutating APIs expose stable permission and runtime errors

系统 SHALL 对团队草稿保存、版本发布、计划确认、任务分配、暂停/恢复/取消、Artifact 交付和运行配置变更返回稳定错误类别，并不泄露凭据明文。

#### Scenario: Member saves team configuration
- **WHEN** 普通成员尝试保存团队草稿或发布 TeamVersion
- **THEN** API 返回 403，不修改团队配置或成员绑定

#### Scenario: Runtime capability failure
- **WHEN** 计划或任务引用不支持的 EngineProvider 能力
- **THEN** API 返回 `ENGINE_CAPABILITY_UNSUPPORTED`，保留可读的任务错误和 request_id，不启动引擎

#### Scenario: Configuration revision conflict
- **WHEN** 管理员用过期 TeamVersion/运行配置修订保存更新
- **THEN** API 返回稳定版本冲突，不覆盖已发布或当前生效配置

### Requirement: Reasoning policy API is tenant scoped

系统 SHALL 提供租户范围的思考链策略读取和更新 API：

```text
GET /api/v1/runtime-debug/reasoning-policy
PUT /api/v1/runtime-debug/reasoning-policy
```

#### Scenario: Administrator updates policy

- **WHEN** 当前租户 owner/admin 提交合法的 enabled、retention_days、max_bytes 和 redaction_version
- **THEN** API 保存策略并返回加密状态；策略只影响后续新 Run

#### Scenario: Invalid policy is rejected

- **WHEN** retention_days 不在 1～30 天、max_bytes 超过平台上限或加密 ObjectStore 不可用
- **THEN** API 返回稳定错误码，不更新策略且不创建对象

#### Scenario: Member updates policy

- **WHEN** 普通成员调用策略更新 API
- **THEN** API 返回权限拒绝，不泄露策略存储细节

### Requirement: Run reasoning API enforces participation and admin scope

系统 SHALL 提供：

```text
GET /api/v1/runs/{run_id}/reasoning
DELETE /api/v1/runs/{run_id}/reasoning
GET /api/v1/orchestrations/{orchestration_id}/reasoning
```

#### Scenario: Participant reads user-safe chain

- **WHEN** Conversation 创建者或参与者读取自己有权 Run
- **THEN** API 返回 `USER_SAFE` 正文、状态、sequence、时间和脱敏元数据

#### Scenario: Tenant admin reads admin-debug chain

- **WHEN** 当前租户 owner/admin 读取有权 Run
- **THEN** API 返回 `ADMIN_DEBUG` 正文、来源引擎、脱敏版本、大小、截断和保留状态

#### Scenario: Cross-tenant or unauthorized read

- **WHEN** 用户读取其他租户、未参与 Conversation 或无权团队子 Run
- **THEN** API 返回 `RESOURCE_NOT_FOUND` 语义且不返回 object_ref、正文或存在性信息

#### Scenario: Administrator deletes reasoning

- **WHEN** owner/admin 删除有权 Run 的思考链
- **THEN** API 先阻断正文读取，再异步或幂等删除对象并返回 `DELETED` 或可重试状态

#### Scenario: Delete races with a pending capture upload

- **WHEN** owner/admin 在思考链仍为 `CAPTURING` 时删除，且 Runtime 随后完成对象上传
- **THEN** 索引保持 `DELETED`，迟到对象进入幂等删除或后台重试流程，不恢复正文读取

#### Scenario: Delete before a capture index exists

- **WHEN** owner/admin 删除尚未创建 `CAPTURING` 索引的 queued Run
- **THEN** API 持久化 `DELETED` 墓碑；之后的 Worker 不得重新启用该 Run 的思考链捕获

### Requirement: API does not expose storage bypass

系统 SHALL 不向浏览器返回可绕过授权的长期 ObjectStore URL、密钥引用或正文存储路径，并为正文响应设置 `Cache-Control: no-store`。

#### Scenario: Browser receives reasoning response

- **WHEN** 已授权用户成功读取思考链
- **THEN** 响应只包含展示级正文和受控元数据，日志和错误响应不包含 Prompt、凭据或完整工具 payload

### Requirement: EngineProvider API reflects the runtime available to workers
系统 SHALL 通过 `GET /api/v1/engine-providers` 返回当前执行配置中已启用的 Provider 摘要；清单不得暴露运行命令、SecretRef 或凭据明文。

#### Scenario: DeepSeek is the default in MySQL mode
- **WHEN** MySQL/Compose 服务未设置运行引擎变量并完成启动
- **THEN** API 返回一个 `deepseek_harness` Provider，执行模式为原生模式，且新建 Profile 表单只展示该规范选项

#### Scenario: Operators explicitly select Fake
- **WHEN** MySQL/Compose API 与 Worker 均显式配置 Fake Runtime
- **THEN** API 只公布 Fake Provider，并将其标记为模拟模式

#### Scenario: Create profile for an enabled provider
- **WHEN** 当前租户管理员提交一个当前 API 清单中已注册的 EngineProvider
- **THEN** API 创建相应 ExecutionProfile；租户成员或未注册 Provider 的提交分别收到权限拒绝或稳定的 Provider 不可用错误

#### Scenario: Provider list never exposes credentials
- **WHEN** 任意租户身份读取 Provider 清单
- **THEN** 响应只包含名称、显示名、支持协议、能力和执行模式，不包含命令行、SecretRef 或秘密值

### Requirement: Conversation workbench APIs are tenant scoped and paginated
系统 SHALL 提供 Conversation 列表和消息读取 API，按认证上下文、员工绑定及游标分页范围返回工作台所需的会话摘要。

#### Scenario: List employee conversations
- **WHEN** 已认证用户按 employee_id 查询 Conversation 列表
- **THEN** API 只返回当前租户中用户有权访问且绑定该员工的项目，并提供稳定 next_cursor

#### Scenario: Read another tenant conversation
- **WHEN** 用户查询其他租户或未授权的 Conversation
- **THEN** API 返回统一 not found 结果且不泄露资源存在性

### Requirement: Conversation turns submit asynchronously
系统 SHALL 提供 turn 提交 API，将用户消息、Conversation/Session、幂等键和 Run 创建关联，并对客户端立即返回可查询的异步状态。

#### Scenario: Submit a valid turn
- **WHEN** 已认证用户提交有效文本和幂等键
- **THEN** API 保存消息并返回 HTTP 202、message_id、run_id 和 QUEUED 状态，不等待 Runtime 完成

#### Scenario: Retry a turn with changed content
- **WHEN** 客户端复用幂等键但消息摘要不同
- **THEN** API 返回稳定的 IDEMPOTENCY_CONFLICT 且不创建第二个 Run

### Requirement: Approval APIs authorize one exact preview action
系统 SHALL 提供审批查询、确认和拒绝 API，并在服务端校验租户范围、Run 提交者身份、有效期、当前预览摘要和幂等键。

#### Scenario: Approve a current preview
- **WHEN** 同租户获批用户确认未过期且摘要匹配的审批
- **THEN** API 原子记录批准人和时间并使唯一绑定动作可由 Worker 领取

#### Scenario: Approve a stale or mismatched preview
- **WHEN** 预览已过期或客户端提交的摘要不匹配
- **THEN** API 拒绝批准且不排队任何写操作

#### Scenario: Another tenant user tries to approve
- **WHEN** 同租户中非 Run 提交者调用确认 API
- **THEN** API 返回稳定的授权拒绝且不排队任何写操作

### Requirement: Run cancellation is authorized by the Run submitter
系统 SHALL 仅允许同租户 Run 提交者请求取消工作台 Run；授权身份必须来自认证上下文。

#### Scenario: Submitter cancels a queued or running Run
- **WHEN** Run 提交者请求取消属于自己的 Run
- **THEN** QUEUED Run 直接返回 CANCELLED，已领取 Run 返回 CANCELLING 并由 Worker 处理 Runtime 取消

#### Scenario: Another user cancels a Run
- **WHEN** 非 Run 提交者请求取消该 Run
- **THEN** API 返回稳定的授权拒绝且 Run 状态保持不变
