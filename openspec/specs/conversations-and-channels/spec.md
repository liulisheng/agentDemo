# conversations-and-channels Specification

## Purpose

为 Web、单聊、群聊和未来 IM 接入提供统一的 Conversation、Message、Participant、AgentBinding 和 Channel Adapter 行为，并控制哪些消息可以启动 Run。

## Requirements

### Requirement: Conversation is independent from Session

系统 SHALL 将用户可见 Conversation 与数字员工的 Session 分开建模，一个 Conversation 可以绑定多个数字员工，每个数字员工拥有独立 Session；Conversation 创建时必须固定 `SINGLE_AGENT` 或 `TEAM` 模式。

#### Scenario: Single-agent conversation
- **WHEN** 用户创建 `SINGLE_AGENT` Conversation 并绑定一个 ACTIVE 数字员工
- **THEN** 系统维护共享可见消息、一个 AgentBinding 和一个固定 Session，用户消息继续创建单个 Run

#### Scenario: Multi-agent group
- **WHEN** 群聊绑定两个 ACTIVE 数字员工并固定 `TEAM` 模式
- **THEN** 系统维护共享可见消息、多个独立 Agent Session 和一个 ConversationTeamBinding

#### Scenario: Mode cannot be changed in place
- **WHEN** 用户尝试把已有 `SINGLE_AGENT` Conversation 原地改为 `TEAM`
- **THEN** 系统拒绝原地转换，并要求创建新的 TEAM Conversation

### Requirement: Message ingress is normalized
系统 SHALL 将 Web、IM Webhook 和内部事件转换为包含来源、外部消息 id、会话、参与者和回复关系的统一 Message。

#### Scenario: Duplicate webhook
- **WHEN** 同一个 Channel 重复发送相同 external_message_id
- **THEN** 系统只创建一条内部 Message 且返回原处理结果

### Requirement: Group messages require an explicit trigger

系统 SHALL 根据 Conversation 模式和触发规则启动执行：`SINGLE_AGENT` 消息可以直接创建固定 Session 的 Run；`TEAM` 消息必须命中团队路由规则、用户确认的团队计划或显式团队入口，普通未触发消息只保存而不创建 OrchestrationRun。

#### Scenario: Ordinary single-agent message
- **WHEN** `SINGLE_AGENT` Conversation 收到一条有效用户消息
- **THEN** 系统为该 Conversation 的固定 Session 创建一个幂等 Run

#### Scenario: Ordinary group message
- **WHEN** 群聊消息没有 @提及、命令或规则命中
- **THEN** 系统保存消息但不创建 Run

#### Scenario: Mentioned agent
- **WHEN** 群聊消息 @提及某个 ACTIVE 数字员工
- **THEN** 系统只为被提及的 AgentBinding 创建 Run

#### Scenario: Ordinary team message
- **WHEN** `TEAM` Conversation 消息没有 @提及、命令、启用路由规则或团队提交入口
- **THEN** 系统保存消息但不创建 OrchestrationRun 或子 Run

#### Scenario: Mentioned team route
- **WHEN** `TEAM` Conversation 消息命中有效 @提及、命令或团队路由规则
- **THEN** 系统创建一个 OrchestrationRun，由 Router Agent 生成任务计划并按确认策略继续

#### Scenario: Agent message does not create a new team loop
- **WHEN** 团队成员 Agent 的消息被其他成员接收但未命中显式 A2A 规则
- **THEN** 系统不创建新的 OrchestrationRun，并记录 loop prevention 事件

### Requirement: Channel delivery is retryable
系统 SHALL 为出站消息记录目标渠道、幂等键、投递状态、外部消息 id 和重试信息。

#### Scenario: Delivery retry
- **WHEN** IM 平台暂时不可用
- **THEN** 系统保留 Outbound Delivery 并按策略重试，不重复创建业务 Run

### Requirement: Agent messages cannot create uncontrolled loops
系统 SHALL 标识消息来源和路由深度，并阻止 Agent 消息在没有明确规则时再次触发 Agent。

#### Scenario: Agent-to-agent loop
- **WHEN** 一个 Agent 的回复被另一个 Agent 接收但未命中显式 A2A 或路由规则
- **THEN** 系统不启动新的 Run 并记录 loop prevention 事件

### Requirement: Conversation sessions inherit the Deployment runtime configuration

系统 SHALL 在 Conversation 创建 Session 时分别解析 Deployment/User/Tenant EngineProfile 与 ModelRoute 配置，并将解析结果和来源固定到该 Session 的后续 Run。

#### Scenario: Start a conversation with configured Deployment
- **WHEN** 用户为 `ACTIVE` 且已配置的 Deployment 新建 Conversation/Session
- **THEN** Session 固定该 Deployment 当前运行配置修订，工作台显示其 Profile、ModelRoute 和配置修订摘要

#### Scenario: Inherit the Session creator's user default
- **WHEN** 用户为 `INHERIT` Deployment 创建 Conversation/Session 且用户与租户都有默认 Profile
- **THEN** Session 使用创建者的用户默认 Profile，并显示 `USER_DEFAULT` 来源

#### Scenario: Resolve engine and model from separate scopes
- **WHEN** Session 创建者的个人 EngineProfile 默认存在，但个人 ModelRoute 默认未设置且租户配置了 ModelRoute 默认
- **THEN** Session 使用用户 EngineProfile 与租户 ModelRoute，分别显示两个解析来源

#### Scenario: Shared conversation does not switch to another participant's default
- **WHEN** 另一位参与者向已创建的 Conversation 提交新 Run，且其个人默认引擎与 Session Profile 不同
- **THEN** 新 Run 继续使用该 Session 固定的引擎和模型，不按提交人的个人默认重新解析

#### Scenario: Deployment configuration changes after Session creation
- **WHEN** 管理员为 Deployment 保存新的运行配置修订
- **THEN** 已有 Conversation/Session 和 Run 保持旧修订，新建 Conversation/Session 使用新修订

#### Scenario: Global default changes after Session creation
- **WHEN** 用户或管理员更换用户/租户 EngineProfile 默认或 ModelRoute 默认
- **THEN** 后续新 Session 分别按新作用域解析，已有 Session/Run 继续使用创建时固定的 Profile、ModelRoute 和两个来源

#### Scenario: User expects new configuration in an existing conversation
- **WHEN** 用户在配置更新后继续提交到旧 Session 的 Conversation
- **THEN** 工作台明确提示该对话仍使用旧修订，并提供创建新 Conversation 的入口；系统不得静默改变该 Session 的运行环境

#### Scenario: Deployment still needs configuration
- **WHEN** 用户尝试为 `PENDING_CONFIGURATION` Deployment 创建 Conversation/Session
- **THEN** 工作台展示“请先配置运行环境”并链接到有权限的配置入口，不保存空白会话或用户消息

#### Scenario: Member cannot edit Deployment configuration
- **WHEN** 普通运行成员查看对话运行信息
- **THEN** 系统允许其查看该 Session 使用的配置修订摘要，但不展示 SecretRef 明文或配置保存操作

#### Scenario: No profile can be resolved for an inherited Deployment
- **WHEN** 用户为 INHERIT Deployment 创建 Session 但所有可用作用域都没有 ACTIVE ExecutionProfile
- **THEN** 系统返回 `RUNTIME_CONFIGURATION_REQUIRED` 且不创建空 Session 或 Conversation

### Requirement: Workbench displays answer strategy and runtime phases

系统 SHALL 在员工对话和团队协作工作台主时间线中显示思考、上下文准备、任务拆解、工具、审批、结果汇总和答复等结构化阶段；同时允许有权用户查看其授权范围内的脱敏思考链。

#### Scenario: Participant reads employee reasoning chain

- **WHEN** 用户是员工 Conversation 的创建者或参与者，且该 Run 有可用思考链
- **THEN** 工作台显示结构化阶段，并提供“查看思考链”入口；读取内容为 `USER_SAFE`，按服务端 sequence 和本地时间展示

#### Scenario: Participant explicitly opens the reasoning chain

- **WHEN** 页面显示“查看思考链”入口但用户尚未点击
- **THEN** 工作台不请求正文、不产生思考链读取审计；点击后才读取正文，收起面板后停止轮询

#### Scenario: Participant reads team reasoning chain

- **WHEN** 用户有权访问 TEAM Conversation，且 Router、成员或 Finalizer 子 Run 有思考链
- **THEN** 工作台按角色和子 Run 分开展示结构化阶段，并提供对应的脱敏思考链入口，不混合不同 Agent 的正文

#### Scenario: Raw reasoning is unavailable

- **WHEN** 策略关闭、引擎不提供正文、捕获失败、正文已过期或已删除
- **THEN** 工作台保留结构化阶段，并显示对应的 `DISABLED`、`UNAVAILABLE`、`EXPIRED` 或 `DELETED` 状态

#### Scenario: Unauthorized participant reads reasoning chain

- **WHEN** 用户不是 Conversation 参与者、无权读取团队子 Run 或请求其他租户 Run
- **THEN** API 按资源不存在处理，工作台不展示正文或对象引用

#### Scenario: Deep thinking run is displayed
- **WHEN** Run 使用深度思考、高推理强度和标准答复策略
- **THEN** 工作台显示这些策略摘要，并按顺序显示“思考中”“调用工具”“生成答复”等阶段

#### Scenario: Raw reasoning is not displayed
- **WHEN** Runtime 产生内部思考内容
- **THEN** 工作台只显示阶段、状态和安全摘要，不显示原始思考链或隐藏 Prompt

#### Scenario: Strategy changes after Session creation
- **WHEN** 管理员修改 Deployment 默认回答策略后打开旧 Conversation
- **THEN** 工作台继续显示旧 Session/Run 的固定策略，并提示新配置只对新 Session 生效

### Requirement: Workbench event times have second precision
系统 SHALL 为 Conversation 列表、消息、思考阶段、工具事件、审批和 Run 状态显示本地时间到秒，并以服务端顺序字段处理同秒事件。

#### Scenario: Display a message timestamp
- **WHEN** 工作台加载包含 `created_at` 的用户或助手消息
- **THEN** UI 显示包含日期、小时、分钟和秒的本地时间

#### Scenario: Multiple events share a second
- **WHEN** 思考、工具和结果事件的本地时间相同到秒
- **THEN** UI 按消息 `sequence_no` 或 Trace `sequence` 保持确定顺序

#### Scenario: Loading, empty, error and read-only states
- **WHEN** 对话、消息或 Run 查询处于加载、空、失败或成员只读状态
- **THEN** UI 使用与现有原型一致的浅色管理台样式展示对应状态，不显示可执行的管理员操作

### Requirement: Strategy panel can start a pinned Conversation
系统 SHALL 从运行策略面板提供“保存并新建对话”操作；新 Conversation/Session 必须使用保存后解析出的策略、引擎、模型和配置修订。

#### Scenario: Start conversation with real model strategy
- **WHEN** 管理员保存有效策略并点击新建对话，然后提交一条用户消息
- **THEN** 工作台显示真实 ModelRoute 的 Run、固定策略快照、阶段事件和助手答复

#### Scenario: Start is blocked by incompatible configuration
- **WHEN** 策略、EngineProvider 和 ModelRoute 不兼容
- **THEN** 工作台显示可定位错误，不创建空 Conversation、不发送用户消息、不切换 Fake

#### Scenario: Refresh preserves the real response
- **WHEN** 真实模型 Run 成功后用户刷新工作台
- **THEN** USER/ASSISTANT 消息、策略快照、阶段时间和 Run 状态仍可从服务端恢复

### Requirement: Conversation mode is exposed consistently in the workbench

系统 SHALL 在同一执行工作台提供“数字员工对话”和“团队协作”两个互斥模式，并让右上角只显示当前模式对应的上下文选择器。

#### Scenario: Team workbench context
- **WHEN** 用户切换到团队协作模式
- **THEN** 右上角显示当前团队和团队配置入口，左侧只显示团队 Conversation，不显示当前数字员工选择器

#### Scenario: Single-agent workbench context
- **WHEN** 用户切换到数字员工对话模式
- **THEN** 右上角显示当前数字员工和运行配置入口，左侧只显示单员工 Conversation，不显示当前团队选择器
- **AND** 员工会话列表只返回 `SINGLE_AGENT` Conversation，不混入同一员工作为 TeamMember 参与的团队对话

### Requirement: Continue as team creates a new Conversation

系统 SHALL 提供从单员工 Conversation 继续为团队协作的入口，并返回新 Conversation 与来源 Conversation 的关联。

#### Scenario: Continue with a published team
- **WHEN** 用户选择已发布 TeamVersion 并点击“以团队协作继续”
- **THEN** 系统创建新的 TEAM Conversation，复制用户可见任务摘要和允许复用的 Artifact 引用，并返回 `source_conversation_id`

#### Scenario: Continue without team permission
- **WHEN** 没有团队访问权限的用户点击团队协作入口
- **THEN** 系统返回 403，不创建新 Conversation，不改变原单员工 Conversation

### Requirement: Conversation history remains mode-compatible

系统 SHALL 让单员工和团队 Conversation 共享 Message、Trace 和时间精度语义，同时按模式展示对应时间线内容。

#### Scenario: Single-agent history restore
- **WHEN** 用户刷新单员工工作台
- **THEN** 系统恢复 USER/ASSISTANT 消息、单个 Run 阶段、策略快照和审批状态，不展示团队任务面板

#### Scenario: Team history restore
- **WHEN** 用户刷新团队工作台
- **THEN** 系统恢复团队消息、OrchestrationRun、任务状态、成员活动、Worker Pool 摘要和产出物交付状态

#### Scenario: Loading, empty, error and read-only states
- **WHEN** 任一模式的 Conversation、任务、活动或 Run 查询处于加载、空、失败或只读状态
- **THEN** 工作台使用当前原型的浅色管理台样式展示对应状态，并隐藏无权限操作

### Requirement: Administrator debugging is explicit and separate

系统 SHALL 为当前租户 owner/admin 提供思考链策略、Run 思考链读取和提前删除入口；这些入口与普通消息、Trace、Usage 和用户答复保持独立。

#### Scenario: Administrator opens reasoning debug panel

- **WHEN** owner/admin 在员工或团队工作台打开一个有权 Run
- **THEN** 工作台显示 `ADMIN_DEBUG` 调试面板、脱敏版本、来源引擎、状态、截断信息和保留期限

#### Scenario: Member cannot see administrator controls

- **WHEN** 普通成员打开工作台或运行配置
- **THEN** 页面隐藏策略写入口、管理员调试标识和删除按钮，但仍显示其有权 Conversation 的 `USER_SAFE` 思考链入口

#### Scenario: Administrator deletes chain

- **WHEN** owner/admin 确认删除思考链
- **THEN** UI 显示成功或可重试错误，正文不可读取，Conversation、Message、Run、Trace 和 Usage 不被删除

### Requirement: Workbench states remain understandable

系统 SHALL 为普通用户和管理员分别提供加载、空、成功、失败、截断、过期、只读和引擎不支持状态，并沿用既有工作台视觉令牌和响应式断点。

#### Scenario: Narrow screen displays reasoning panel

- **WHEN** 浏览器宽度小于既有工作台窄屏断点
- **THEN** 三栏布局按既有顺序堆叠，思考链面板可滚动、可键盘操作且不隐藏租户上下文和权限提示

### Requirement: Conversation messages preserve all completed turns
系统 SHALL 在同一 Conversation/Session 中按服务端序号持久化并恢复每轮 USER 消息和确定性 ASSISTANT 答复；加载后续 turn 不得删除或替换先前答复。

#### Scenario: Restore two completed turns
- **WHEN** 用户在同一 Session 完成第一轮和第二轮问答后重新读取 Conversation 消息
- **THEN** API 按顺序返回两条 USER 和两条 ASSISTANT 消息，前端同时展示两轮答复

#### Scenario: Second run is still active
- **WHEN** 第二轮尚未完成
- **THEN** 第一轮已完成答复继续展示，第二轮只展示已持久化的用户消息和当前 Run 状态

#### Scenario: Run result is uncertain
- **WHEN** Runtime 返回 UNKNOWN、取消或不可证明的失败
- **THEN** 系统不生成成功 ASSISTANT 答复，不覆盖历史答复，并保留 Run 的错误/对账状态

#### Scenario: Unauthorized tenant reads history
- **WHEN** 其他租户或非 Conversation participant 请求消息
- **THEN** 系统按既有资源不存在/拒绝语义返回，不泄露任何历史正文

### Requirement: Employee workbench lists conversations within tenant scope
系统 SHALL 提供按当前认证租户和员工绑定查询 Conversation 的稳定游标分页结果，并为每项返回可授权展示的最后消息摘要、更新时间、最新 Run 状态和待审批数量。

#### Scenario: List conversations for one employee
- **WHEN** 用户为指定员工打开工作台并请求下一页
- **THEN** 系统只返回该用户有权访问且绑定该员工的 Conversation，并按更新时间和 conversation_id 稳定排序

#### Scenario: Conversation contains a pending approval
- **WHEN** Conversation 最新 Run 正在等待写操作审批
- **THEN** 列表项显示 AWAITING_APPROVAL 和待处理数量，且不把该摘要当作审批授权

### Requirement: User turns create recoverable asynchronous runs
系统 SHALL 将工作台中的用户消息、幂等键和对应的数字员工 Session 关联，并为有效 turn 创建可查询的持久化 Run。

#### Scenario: Submit a new employee task
- **WHEN** 用户向当前 Conversation 提交有效消息和幂等键，并可选指定员工
- **THEN** 系统保存消息并创建 QUEUED Run，立即返回 Run 标识而不等待 Harness 完成

#### Scenario: Conversation has multiple active employee bindings
- **WHEN** 用户提交 turn 时未指定员工，且 Conversation 有多个 ACTIVE AgentBinding
- **THEN** 系统拒绝请求并且不创建 Message 或 Run；用户指定一个有权访问的 employee_id 后才提交

#### Scenario: Retry the same turn
- **WHEN** 用户使用相同幂等键和相同消息摘要重试
- **THEN** 系统返回同一个消息/Run 结果且不重复启动员工

#### Scenario: Retry a turn with a changed request digest
- **WHEN** 用户复用幂等键但消息、Conversation、Session 或固定 RunSnapshot 摘要不同
- **THEN** 系统返回 IDEMPOTENCY_CONFLICT，且不新增 Message 或 Run

#### Scenario: Restore a conversation with an approval
- **WHEN** 用户重新打开含待审批 Run 的 Conversation
- **THEN** 系统恢复消息顺序、Run 状态和该审批的预览入口

### Requirement: Workbench distinguishes internal execution events
系统 SHALL 在工作台主时间线优先展示用户消息、实际工具调用与结果、审批状态和员工答复；Session、上下文和 Runtime/Model 内部事件 SHALL 默认收起，并在展开时提供中文说明。

#### Scenario: Hide implementation details by default
- **WHEN** 一个 Run 含有多个 Harness Runtime/Model 内部事件
- **THEN** 主时间线显示用户可理解的消息、工具活动和最终答复，并提供包含内部事件数量的折叠入口

#### Scenario: Inspect internal event details
- **WHEN** 用户展开 Run 的执行详情
- **THEN** 系统按时间顺序显示内部事件的中文含义和状态，同时保留必要的原始事件类型用于诊断
