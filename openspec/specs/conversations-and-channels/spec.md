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

系统 SHALL 将“数字员工对话”和“团队协作”作为管理台中的独立同级运行入口；“运行工作台”作为轻量入口链接到两种运行方式，不再通过模式切换承载两种 Conversation 工作台。

#### Scenario: Workbench navigation exposes peer entries
- **WHEN** 用户打开管理台导航
- **THEN** 用户可以从与“运行工作台”同级的入口分别打开“数字员工对话”和“团队协作”
- **AND** 当前入口以选中状态标识

#### Scenario: Runtime workbench is a lightweight launcher
- **WHEN** 用户打开“运行工作台”
- **THEN** 页面提供“数字员工对话”和“团队协作”的入口说明与链接，不调用或假设存在统一 Run/Orchestration 聚合列表 API

#### Scenario: Single-agent workbench context
- **WHEN** 用户打开“数字员工对话”
- **THEN** 页面只显示 `SINGLE_AGENT` Conversation、当前数字员工和该模式运行信息，不显示团队任务面板
- **AND** 员工会话列表只返回 `SINGLE_AGENT` Conversation，不混入同一员工作为 TeamMember 参与的团队对话

#### Scenario: Team workbench context
- **WHEN** 用户打开“团队协作”
- **THEN** 页面只显示 `TEAM` Conversation、已发布 TeamVersion 选择器、团队任务和成员活动，不显示单个数字员工选择器
- **AND** 用户可从该页进入团队管理，但不能在运行会话页面编辑或发布 TeamVersion

#### Scenario: Legacy workbench route remains compatible
- **WHEN** 用户打开旧的运行工作台单聊/团队模式路径
- **THEN** 系统将其导航到对应独立入口并保留 Conversation 标识，不改变 Conversation 模式、Session 或历史记录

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

#### Scenario: Remote write result is uncertain
- **WHEN** 已开始的 Run 包含远端写调用且其结果无法证明
- **THEN** 系统提示结果待确认、不得自动重试，并建议只读核对对应远端系统后由管理员对账

#### Scenario: Run lease expires before execution starts
- **WHEN** STARTING Run 的租约过期且 started_at 为空
- **THEN** 系统 fencing 旧 Worker 并将 Run 重新排队一次，不把对话置为 UNKNOWN 或 INTERRUPTED

#### Scenario: Pre-start recovery is exhausted
- **WHEN** 同一 Run 自动恢复后再次在 started_at 为空时租约过期
- **THEN** 系统将 Run 标记为可理解的启动失败，不提示远端对账，且不自动继续重放

#### Scenario: Run start time is unavailable
- **WHEN** Run 状态为 UNKNOWN 但开始时间字段缺失，或错误类别不能确定失败阶段
- **THEN** 系统维持通用结果待确认提示，不推断远端操作未执行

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
系统 SHALL 在员工工作台主时间线清楚呈现用户消息、员工答复、实际工具动作/有用结果摘要和需用户处理的审批或失败；重复的 Runtime/Model 内部阶段 SHALL 合并或默认收起。工作台 SHALL 提供默认收起且明确标注排查用途的“运行日志”入口，按时间顺序显示脱敏内部步骤；不得将包含会话消息的时间跨度标成 Run 执行耗时。

#### Scenario: Hide repetitive model phases by default
- **WHEN** 一个 Run 含多个上下文准备、模型处理或结果汇总内部事件，但没有不同的用户可理解结果
- **THEN** 主时间线不逐条显示这些重复阶段，以单个有意义的当前进展/最终答复呈现，并提供带记录数的折叠“运行日志”入口

#### Scenario: Hide implementation details by default
- **WHEN** 一个 Run 含有多个 Harness Runtime/Model 内部事件
- **THEN** 主时间线显示用户可理解的消息、有效工具活动和最终答复，并提供默认收起的运行日志入口

#### Scenario: Show a useful tool action and result summary
- **WHEN** Run 调用 DolphinScheduler 或其他受控工具并获得有用结果
- **THEN** 主时间线用工具可识别名称、简短动作/结果摘要和成功状态展示，不重复渲染底层 request/result/model 事件

#### Scenario: Keep actionable failure and approval visible
- **WHEN** Run 发生需要用户决定的审批、失败、取消或不确定结果
- **THEN** 主时间线直接展示稳定状态和用户可采取的下一步，不将其隐藏在运行日志中

#### Scenario: Inspect internal event details
- **WHEN** 用户主动展开“运行日志”
- **THEN** 系统按时间顺序显示内部步骤的中文含义、工具名、状态、时间和脱敏错误/结果摘要，并保留必要的原始事件类型用于诊断

#### Scenario: Understand diagnostic logs
- **WHEN** 用户查看“运行日志”入口
- **THEN** 系统说明这些记录主要用于故障排查、正常使用无需查看；重复记录不表示重复执行任务

#### Scenario: Run status reflects the latest Run state
- **WHEN** Run 的 Trace 根事件仍记录启动时的 `running`，而 Run 查询已返回终态
- **THEN** 运行日志中的任务运行状态显示当前 Run 查询的终态；不得把历史启动状态显示为“进行中”

#### Scenario: Execution details respect conversation authorization
- **WHEN** 用户没有当前 Conversation 的参与者读取权限
- **THEN** 系统不返回主时间线和运行日志；有权 Viewer 可查看脱敏只读详情但不能获得写入控件

#### Scenario: Loading or failed trace query
- **WHEN** Trace/运行日志仍在加载或查询失败
- **THEN** 工作台显示可重试状态，不伪造工具成功记录，已加载的用户消息和最终答复继续可见

### Requirement: Tenant administrators configure employee conversation file policy
系统 SHALL 在员工专属 Deployment 运行配置中向租户管理员提供工作区文件策略；配置按租户隔离，只有启用并发布的策略才能影响新建 Conversation/Session。

#### Scenario: Administrator enables bounded file workspace
- **WHEN** 租户管理员为员工 Deployment 启用文件工作区并保存有效策略
- **THEN** 系统固定 WorkspaceProfile 版本、允许的读取/创建/编辑/删除操作、文件类型与大小配额和保留策略，并提示仅新 Conversation/Session 生效

#### Scenario: Member views runtime file policy
- **WHEN** 普通成员查看员工 Deployment 或当前 Run 配置
- **THEN** 系统以只读方式显示已授权文件范围、保留策略和配额，不显示配置保存操作或 Secret 明文

#### Scenario: Policy is invalid or worker unsupported
- **WHEN** 管理员选择不支持的配置、超出租户上限的配额或尚未接通的 Workspace/Sandbox Provider
- **THEN** 系统拒绝保存/发布并显示可定位原因，不显示为已启用，也不为新 Session 创建空工作区

### Requirement: Single-agent workbench presents workspace files and Run artifacts
系统 SHALL 在单员工 Conversation 工作台显示当前 Conversation 的工作区文件状态和 Run 产出 Artifact，并提供符合用户权限的预览、下载和变更来源信息。

#### Scenario: Employee creates a file in the current conversation
- **WHEN** 员工 Run 在工作区创建或更新文件
- **THEN** 工作台显示文件名、类型、大小、Run 来源、扫描/同步状态，并在 READY 后提供预览和下载操作

#### Scenario: User uploads a file for editing
- **WHEN** 用户将有权访问的附件加入当前 Conversation 并要求员工编辑
- **THEN** 工作台显示该附件进入工作区的状态；Run 完成后可查看原始文件和编辑后 Artifact 的关联

#### Scenario: Workspace file list is empty
- **WHEN** 当前 Conversation 工作区没有文件且没有待处理 Artifact
- **THEN** 工作台显示空状态和可理解的使用提示，不显示不可用的下载操作

#### Scenario: Workspace or artifact query is loading or fails
- **WHEN** 文件清单或 Artifact 查询处于加载、超时或失败状态
- **THEN** 工作台显示加载或错误反馈、保留消息时间线，并提供有界重试入口

#### Scenario: Read-only member views conversation files
- **WHEN** 具有 Conversation 读取权限但无运行操作权限的成员打开文件面板
- **THEN** 成员可预览和下载授权 READY Artifact，但不能发起新的员工 Run、删除工作区文件或修改权限

#### Scenario: Conversation contains many files
- **WHEN** 当前 Conversation 的文件和 Artifact 数量超过文件面板可视高度
- **THEN** 文件列表在自身滚动容器中显示全部条目，滚动文件列表不移动消息时间线或 Run 快照，且滚动容器可通过键盘访问

#### Scenario: Employee deletes a current conversation file
- **WHEN** 用户在对话中明确要求删除当前 Conversation 工作区内指定文件
- **THEN** 工作台显示该文件移入 7 天可恢复删除区的结果，其他文件和不可变 Artifact 保持不变

#### Scenario: User restores a deleted workspace file
- **WHEN** 用户在保留期内要求员工恢复当前 Conversation 删除区中的文件
- **THEN** 工作台显示恢复结果；存在同名文件时保留两者并要求用户选择目标名称，不覆盖现有内容

#### Scenario: User switches tenant or opens an unrelated conversation
- **WHEN** 用户切换租户或打开未授权的 Conversation
- **THEN** 工作台清除前一 Conversation 的工作区文件并只加载当前租户和 Conversation 授权结果

### Requirement: Conversation files and delivery versions use one file entry
单员工工作台 SHALL 以 WorkspaceFile 和其精确 `artifact_id` 关联的最新 Artifact 合并为一个主条目；未关联到活动 WorkspaceFile 的不可变 Artifact SHALL 放入单独折叠的历史交付版本区，不得仅凭 basename 猜测文件关系。

#### Scenario: Workspace file has a ready Artifact
- **WHEN** 当前 Conversation 中一个活动工作区文件已登记 READY Artifact
- **THEN** 工作台只显示一个主文件条目，标记工作区副本和 READY 版本，并在该条目提供预览与下载操作

#### Scenario: Workspace file has no ready Artifact
- **WHEN** 当前工作区文件还没有 Artifact，或其 Artifact 仍在扫描或已失败
- **THEN** 工作台仍显示一个工作区文件条目及收集/扫描/失败状态，且在 READY 前不显示可用的预览和下载操作

#### Scenario: Historical Artifact is not linked to the current workspace row
- **WHEN** Conversation 含有未被任一活动 WorkspaceFile.artifact_id 引用的历史 Artifact
- **THEN** 工作台将其放在默认折叠的历史交付版本区，并为每个独立 Artifact 显示文件名、来源 Run、扫描状态和 READY 预览/下载操作

#### Scenario: Artifact has no current workspace copy
- **WHEN** 一个历史或已删除工作区文件仅剩保留 Artifact
- **THEN** 工作台仍显示该 Artifact 条目或版本历史，标记无活动工作区副本，并保留所有 READY 版本的读取入口

#### Scenario: Viewer reads the unified file list
- **WHEN** 只读 Conversation participant 打开会话文件区
- **THEN** 工作台允许其查看有权访问的工作区状态和 READY Artifact，但不显示文件写入、删除或策略修改操作

#### Scenario: File list query is empty or unavailable
- **WHEN** 会话文件查询为空、加载中或失败
- **THEN** 工作台分别显示空状态、加载状态或可重试错误状态，不隐藏对话时间线或租户上下文

### Requirement: Conversation file lists refresh after a Run completes
当当前 Conversation 的 Run 进入终态后，工作台 SHALL 重新读取该 Conversation 的 WorkspaceFile 和 Artifact 列表，使本次 Run 收集的文件及时可见。

#### Scenario: Run creates a READY Artifact
- **WHEN** Worker 已完成本次 Run 的 Artifact 收集并将 Run 标记为 SUCCEEDED
- **THEN** 工作台刷新会话文件查询，并显示 ACTIVE 工作区副本及其 READY Artifact 的预览/下载操作

#### Scenario: Run has no file output
- **WHEN** Run 进入终态但没有新增或修改文件
- **THEN** 文件列表刷新后保留既有文件或显示空状态，不保留过期的加载状态

#### Scenario: File query refresh fails
- **WHEN** Run 进入终态后文件列表刷新请求失败
- **THEN** 对话和 Run 结果仍保持可见，文件区显示可重试错误，不将刷新失败解释为文件不存在

### Requirement: Workbench explains failed Run reasons

员工对话工作台 SHALL 将 Run 的稳定 `error_category` 转换为对当前 Conversation 参与者可理解的失败原因、执行影响和下一步建议；即使 Run 尚未产生 Trace span 也必须展示。工作台 MUST NOT 展示原始异常正文、凭据、Prompt 或宿主路径。

#### Scenario: Sandbox provider is unavailable before execution

- **WHEN** Run 以 `SANDBOX_PROVIDER_UNAVAILABLE` 失败且没有 Runtime Trace span
- **THEN** 工作台显示“沙箱执行环境当前不可用，任务尚未执行，也没有回退到 Worker 宿主机”，并建议联系管理员完成后端验收后重试；运行日志入口仍可展开并说明本次 Run 没有可用日志

#### Scenario: A known runtime configuration error occurs

- **WHEN** Run 以已知稳定类别（例如 `ENGINE_CONFIGURATION_REQUIRED` 或 `SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED`）失败
- **THEN** 工作台显示与该类别对应的安全中文原因和可执行的下一步，不把类别名称当作唯一提示

#### Scenario: An unrecognized or missing error category occurs

- **WHEN** Run 失败但 `error_category` 未知或为空
- **THEN** 工作台显示通用失败说明，提示用户展开运行日志或联系管理员，不显示未经映射的后端异常正文

#### Scenario: Run details are unavailable

- **WHEN** Run 状态已显示失败但 Run 详情仍在加载或查询失败
- **THEN** 工作台保留失败状态并显示可理解的通用说明，不把查询失败解释成 Run 成功或结果为空

#### Scenario: Conversation participant reads the failure

- **WHEN** 当前用户是该 Conversation 的授权参与者
- **THEN** 工作台只展示该 Run 的稳定错误类别对应的安全说明和该用户有权查看的执行详情

#### Scenario: User requests another tenant's failed Run

- **WHEN** 用户不是目标 Run/Conversation 的授权参与者或属于其他租户
- **THEN** API 按既有资源授权规则拒绝查询，工作台不泄露失败原因、Run 快照或 Trace
