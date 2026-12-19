# execution-engines Specification

## Purpose

为平台提供可替换的 Agent 执行引擎边界，使 DeepSeek Harness、Codex app-server、Codex exec、其他 CLI 和 Fake 引擎能够由平台配置选择并共享 Session、Run、事件、取消和错误语义。

## Requirements

### Requirement: Engine exposes a common lifecycle
系统 SHALL 为每个执行引擎提供启动、创建 Session、恢复 Session、执行 Run、取消和关闭的统一语义。

#### Scenario: Start and run engine
- **WHEN** Worker 根据已解析的 ExecutionProfile 启动引擎并提交 Run
- **THEN** 平台创建可关联的 Session 和 Run，并接收统一结果或事件

### Requirement: Engine selection follows profile policy
系统 SHALL 根据平台、租户、用户范围的 ExecutionProfile 选择引擎，优先级为用户、租户、平台、系统默认。

#### Scenario: User override
- **WHEN** 用户级配置存在且处于 ACTIVE 状态
- **THEN** 新 Run 使用用户级引擎配置并记录解析来源

### Requirement: Unsupported capability is explicit
系统 SHALL 在引擎不支持恢复、取消、流式、审批、MCP 或工作区等被请求能力时返回明确能力错误，不静默降级。

#### Scenario: CLI lacks resume
- **WHEN** 用户请求恢复一个 Generic CLI 引擎无法恢复的 Session
- **THEN** 系统返回 unsupported capability，并保留原 Session 状态

### Requirement: Engine process is isolated from platform API
系统 SHALL 通过受控 Worker 和 Sandbox 启动引擎进程，平台 API 不直接执行未经策略授权的宿主命令。

#### Scenario: Malformed CLI arguments
- **WHEN** EngineProfile 包含非法命令参数或未授权工作目录
- **THEN** Worker 拒绝启动且不执行宿主进程

### Requirement: Run result is engine-neutral
系统 SHALL 将不同引擎的结果转换为统一的 RunResult、EngineEvent、ToolCall 和 Usage 语义，并保留原始供应商请求引用。

#### Scenario: Codex event conversion
- **WHEN** Codex app-server 发送流式 Agent message 或 tool event
- **THEN** 平台将其转换为统一事件并关联 session_id、run_id、trace_id

### Requirement: Runtime-owned state remains opaque
系统 SHALL 将 Runtime 的 Session、Thread、内部上下文、私有记忆、工作区和结果状态作为 opaque 引用管理，不要求不同引擎共享或迁移其内部格式。

#### Scenario: Switch engine for a new run
- **WHEN** 用户把部署从 DeepSeek Harness 切换到 Codex
- **THEN** 新 Run 创建新的 Runtime Session，原引擎引用仍保留在历史审计中

### Requirement: Adapter does not reimplement the runtime loop
系统 SHALL 通过 Runtime Adapter 调用供应商的 Agent Loop、上下文压缩、内部工具循环和环境操作，并只在平台边界处理业务策略、权限、事件和用量。

#### Scenario: Runtime compacts context
- **WHEN** Runtime 在内部执行上下文压缩
- **THEN** 平台接收标准化事件或 Usage，不重新执行另一套压缩流程

### Requirement: Deployment override precedes scoped engine defaults

系统 SHALL 先解析 Deployment 的员工专属 Profile 覆盖；仅在继承模式下依次尝试 Session 创建者的用户、租户、平台和系统默认 Profile。

#### Scenario: Deployment has an explicit employee profile
- **WHEN** Deployment 处于 `OVERRIDE` 且 Session 创建者存在不同的用户默认 Profile
- **THEN** Session 使用 Deployment Profile，并记录来源为 `DEPLOYMENT_OVERRIDE`

#### Scenario: User default takes precedence over tenant default
- **WHEN** Deployment 处于 `INHERIT` 且用户和租户都有 ACTIVE 默认 Profile
- **THEN** Session 使用用户默认 Profile，并记录来源为 `USER_DEFAULT`

#### Scenario: Tenant and platform defaults are fallbacks
- **WHEN** Deployment 处于 `INHERIT` 且用户默认不存在
- **THEN** 系统依次使用租户默认、平台默认或系统默认，并记录实际解析来源

#### Scenario: No scoped profile resolves
- **WHEN** Deployment 处于 `INHERIT` 且所有作用域都没有 ACTIVE Profile
- **THEN** 系统返回 `RUNTIME_CONFIGURATION_REQUIRED`，不启动 EngineProvider 或 Fake Engine

### Requirement: EngineProfile and ModelRoute resolve independently

系统 SHALL 对 EngineProfile 与 ModelRoute 分别按 Deployment override、用户、租户、平台/系统的优先级解析，且在执行前验证最终组合兼容。

#### Scenario: Deployment overrides only engine
- **WHEN** Deployment 固定 ExecutionProfile，但没有固定 ModelRoute，且 Session 创建者有个人 ModelRoute 默认
- **THEN** Session 使用 Deployment EngineProfile 和个人 ModelRoute，并分别记录来源

#### Scenario: Deployment overrides only model
- **WHEN** Deployment 固定 ModelRoute，但未固定 ExecutionProfile，且用户没有个人 EngineProfile 默认
- **THEN** Session 使用作用域解析出的 EngineProfile 和 Deployment 显式 ModelRoute，并分别记录来源

#### Scenario: Changing the engine does not alter the selected model
- **WHEN** 用户在默认配置或 Deployment 配置中更换 EngineProfile
- **THEN** 已选择的 ModelRoute 保持不变；Session 创建前独立校验新组合，失败时提示错误且不替换模型

#### Scenario: Engine and model are incompatible
- **WHEN** 分别解析出的 EngineProvider 不支持所选 ModelRoute
- **THEN** Session 创建失败且不改变任一默认绑定，不回退到另一模型或引擎

### Requirement: EngineProvider registry validates engine and model compatibility

系统 SHALL 只允许选择已注册且获租户授权的 EngineProvider，并在创建 Session 前校验 Engine、ModelRoute 和请求能力兼容。

#### Scenario: Select a registered engine and supported model
- **WHEN** Deployment 选择已启用的 EngineProvider 和该 Provider 支持的 ModelRoute
- **THEN** Worker 按固定 EngineProfile/ModelRoute 启动对应 adapter 并将精确引用写入 Session/Run 快照

#### Scenario: Runtime model comes from the selected ModelRoute
- **WHEN** 新 Session 解析出独立 ModelRoute，且 ExecutionProfile 的历史 `model_alias` 为空或不同
- **THEN** Adapter 使用 ModelRoute 的模型名称；不得因 Profile alias 覆盖用户选择

#### Scenario: Model route is incompatible with engine
- **WHEN** 用户选择的 ModelRoute 协议或 Provider 不被 EngineProvider 支持
- **THEN** 系统返回 `ENGINE_MODEL_INCOMPATIBLE` 且不创建 Session/Run

#### Scenario: Requested feature is not supported by the engine
- **WHEN** ExecutionProfile 要求的恢复、取消、MCP、Workspace 或 Sandbox 能力不在 EngineProvider capabilities 中
- **THEN** 系统返回明确能力错误，不静默切换引擎或去掉配置

#### Scenario: Future adapter has not passed registration checks
- **WHEN** 用户尝试选择未注册或未通过隔离/凭据/生命周期验证的 Claude Code 或其他 EngineProvider
- **THEN** API 不向用户展示该选项，或在提交时拒绝且保持原绑定不变

### Requirement: Worker executes with the recipient Deployment snapshot

系统 SHALL 将接收方 Deployment 的 EngineProfile、ModelRoute 和来源解析为 Session/Run 的不可变运行快照，并要求 Worker 只使用该快照选择 EngineProvider 与模型路由。尚未接入 Worker 的 Deployment 级 Workspace/Sandbox/附加审批覆盖必须被显式拒绝，不得静默忽略。

#### Scenario: Execute Run after Deployment configuration update
- **WHEN** Worker 领取一个配置更新前已提交的 Run
- **THEN** Worker 使用 Run 固定的配置修订与资源版本，不读取 Deployment 当前最新配置替换快照

#### Scenario: Execute Run without required local model route
- **WHEN** 新 Session/Run 需要模型路由但接收方 Deployment 未配置有效的本租户 ModelRoute
- **THEN** 控制面在创建 Session/Run 前返回可定位配置错误，Worker 不启动模型请求

#### Scenario: Recipient credential is revoked
- **WHEN** Worker 运行时无法解析快照引用的接收方 SecretRef
- **THEN** Run 以确定性配置/凭据错误结束，不使用发布方凭据、其他租户凭据或 Fake Runtime

#### Scenario: Configuration changes while Run is executing
- **WHEN** 管理员在 Run 运行期间保存新的 Deployment 配置修订
- **THEN** 当前 Run 继续使用原快照，新修订只供之后创建的 Session 使用

#### Scenario: Snapshot excludes secret values
- **WHEN** 运行配置被保存到 RunSnapshot、Trace 或审计记录
- **THEN** 系统仅保存受控 SecretRef 和必要的非敏感配置摘要，不保存 API Key、密码或环境变量明文

#### Scenario: Unsupported Deployment environment override is not ignored
- **WHEN** Deployment 修订含有与精确 ExecutionProfile 不一致的 Workspace/Sandbox 覆盖，或含有未接入工具审批流程的附加审批策略
- **THEN** 新 Session 在 EngineProvider 出站前返回 `ENGINE_CAPABILITY_UNSUPPORTED`，不生成一个看似成功但没有应用该策略的 Run

### Requirement: Runtime accepts a canonical answer strategy
系统 SHALL 使用统一的回答策略描述思考模式、推理强度、推理预算、答复详细程度、输出上限、工具步骤上限和单轮超时，不要求 UI 直接填写供应商私有字段。

#### Scenario: Deep thinking is requested for a compatible engine
- **WHEN** Session 的 EngineProvider 和 ModelRoute 都声明支持深度思考，且 RunSnapshot 请求 `reasoning_mode=DEEP`
- **THEN** RuntimeAdapter 将统一策略映射为该引擎的私有请求，并保留平台 Run 与引擎请求的关联

#### Scenario: Engine does not support a requested strategy
- **WHEN** Run 请求的思考模式、推理强度或推理预算超出 EngineProvider/ModelRoute 能力
- **THEN** 平台在 Runtime 出站前返回明确能力错误，不静默降级、不切换模型、不调用 Fake Runtime

### Requirement: Engine adapters preserve common lifecycle and normalize phases
系统 SHALL 让 DeepSeek Harness、Codex App Server 和 Fake Runtime 通过同一 RuntimeRequest/RuntimeResult 生命周期交互，并将思考、工具、答复和错误阶段转换为统一事件。

#### Scenario: Adapter maps provider-specific input
- **WHEN** Worker 传入包含 EmployeeContext、ModelRoute、ToolDefinition、MCP 和回答策略的 RuntimeRequest
- **THEN** 对应 Adapter 生成供应商私有请求；平台不把供应商私有字段反向暴露给其他引擎

#### Scenario: Runtime reports thinking and tool phases
- **WHEN** Runtime 返回思考、工具调用、工具结果或最终答复事件
- **THEN** 平台生成关联 `session_id`、`run_id`、`trace_id` 的统一 RuntimeEvent，并可供工作台按顺序展示

#### Scenario: Runtime does not expose raw reasoning
- **WHEN** 引擎返回内部推理或隐藏上下文
- **THEN** 平台只保存阶段、状态、耗时和可用用量摘要，不保存或展示原始思考链

### Requirement: OpenAI-compatible real model execution is explicitly selected
系统 SHALL 提供一个不经过 Fake Runtime 的真实 OpenAI-compatible ModelRoute 验收路径；Worker 通过受控 SecretRef 向配置的 Endpoint 发送受限请求，并返回标准 RuntimeResult。

#### Scenario: Real model request succeeds
- **WHEN** Worker 使用已授权 ModelRoute、可解析 SecretRef 和有效 RuntimeOptions 发送短请求
- **THEN** Run 返回真实模型答复、模型 ID、脱敏 provider request reference、Usage 和标准阶段事件，并标记 execution mode 为 NATIVE

#### Scenario: Real model credential is unavailable
- **WHEN** Worker 无法解析 ModelRoute 的 SecretRef
- **THEN** Run 以 `MODEL_SECRET_UNAVAILABLE` 或稳定凭据错误结束，不切换 Fake、不发送未授权请求

#### Scenario: Real model endpoint times out
- **WHEN**真实 Endpoint 在请求截止时间内没有确定响应
- **THEN** Run 进入现有 FAILED/UNKNOWN 语义，不自动重放可能已到达供应商的请求

### Requirement: Provider-specific strategy mapping remains capability gated
系统 SHALL 将平台 RuntimeOptions 通过 Adapter 映射为 OpenAI-compatible、DeepSeek Harness、Codex App Server 或 Fake 的私有输入；未经协议验证的字段必须在出站前被拒绝或标记未验证。

#### Scenario: OpenAI-compatible strategy is mapped
- **WHEN**真实 ModelRoute 支持平台要求的推理和输出字段
- **THEN** Adapter 只发送允许的供应商参数，并保留平台策略与请求的关联

#### Scenario: Unsupported budget is requested
- **WHEN** Adapter 未声明推理预算能力但面板提交了预算
- **THEN** 平台返回 `ENGINE_CAPABILITY_UNSUPPORTED`，不调用真实模型

### Requirement: Each EngineProvider has an isolated Worker Pool

系统 SHALL 为每个启用的 EngineProvider 提供独立队列、Worker Pool、并发额度、健康状态和心跳；Worker 只能领取与自身 `engine_name` 匹配的 Run。

MySQL Worker 通过 `AGENT_PLATFORM_WORKER_ENGINE_NAMES` 限定其可领取的 EngineProvider。未配置时，部署入口必须退回当前 Runtime Engine；运行时 Worker 将其可服务的引擎写入 V014 心跳。

#### Scenario: Codex worker claims Codex Run
- **WHEN** Codex Worker 请求领取队列任务
- **THEN** 系统只返回 `engine_name=codex_cli` 的 QUEUED Run，不返回 DeepSeek 或 Fake Run

#### Scenario: Engine pool is unavailable
- **WHEN** 任务需要的 EngineProvider Worker Pool 无健康 Worker
- **THEN** 任务保持可恢复的 `BLOCKED` 或等待状态并记录 `ENGINE_POOL_UNAVAILABLE`，不静默切换其他引擎

#### Scenario: Pool health is visible
- **WHEN** 用户查看团队配置或成员活动
- **THEN** 工作台展示 Worker Pool 队列长度、Worker 数量、健康状态和最近心跳，不展示引擎凭据

#### Scenario: Stale worker heartbeat
- **WHEN** 指定 EngineProvider 的 Worker 在 30 秒内没有更新 V014 心跳
- **THEN** 工作台将该 Worker Pool 显示为不可用，并保留 QUEUED Run 供恢复后继续领取

### Requirement: Task capability requirements are checked before execution

系统 SHALL 在创建子 Run 和领取任务前校验任务所需的 Workspace、Sandbox、Tool、MCP、Reasoning、Approval、Context 或输出能力。

#### Scenario: Compatible member engine
- **WHEN** 任务要求 Workspace 且被分配的成员 EngineProvider 支持 Workspace
- **THEN** 系统允许创建子 Run，并将能力校验结果写入任务 Attempt 和 RunSnapshot 摘要

#### Scenario: Unsupported capability
- **WHEN** 任务要求 MCP 但候选成员的 EngineProvider 不支持 MCP
- **THEN** 系统返回 `ENGINE_CAPABILITY_UNSUPPORTED`，不启动 Worker 进程，不移除任务要求

### Requirement: Child Run pins the selected engine and model

系统 SHALL 将团队成员的 EngineProvider、ExecutionProfile、ModelRoute 和运行策略写入子 Run 的不可变快照，Worker 不得读取当前默认配置替换快照。

#### Scenario: Execute a mixed-engine team plan
- **WHEN** 同一 OrchestrationRun 将一个任务分配给 Codex 成员、另一个任务分配给 DeepSeek 成员
- **THEN** 两个子 Run 分别进入对应队列并使用各自固定的 EngineProvider、ModelRoute 和 Session

#### Scenario: Runtime config changes during execution
- **WHEN** 管理员在子 Run 执行期间发布新的 ExecutionProfile 或 ModelRoute
- **THEN** 当前子 Run 继续使用旧快照，新配置只影响之后创建的 Session/Run

#### Scenario: Engine switch is requested for a running Session
- **WHEN** 用户尝试在同一 Session 中途切换 EngineProvider
- **THEN** 系统拒绝切换并要求创建新的 Session/Run，原引擎引用保留在审计中

### Requirement: Cross-engine context uses normalized task outputs

系统 SHALL 通过平台标准化 TaskOutput、结构化结果和 Artifact 引用向不同引擎传递上下文，不共享供应商私有 Session、Thread、隐藏 Prompt 或凭据。

#### Scenario: DeepSeek result is consumed by Codex
- **WHEN** DeepSeek 成员完成上游任务且 Codex 成员依赖其结果
- **THEN** Codex Run 接收任务摘要、结构化结果和租户授权的 Artifact 引用，不接收 DeepSeek 私有 Session 引用

#### Scenario: Sensitive runtime state is excluded
- **WHEN** Scheduler 生成下游任务上下文
- **THEN** 上下文不包含 SecretRef 明文、原始思考链或不必要的完整工具响应

### Requirement: Engine errors remain explicit in task state

系统 SHALL 将 Worker Pool 不可用、引擎能力不支持、ModelRoute 协议不兼容、凭据失败、超时和取消转换为稳定错误，并保留子 Run 与 TaskAttempt 关联。

#### Scenario: Engine timeout
- **WHEN** Worker 在任务截止时间内未得到确定 RuntimeResult
- **THEN** 子 Run 使用现有 FAILED/UNKNOWN 语义结束，任务根据重试策略进入 READY、BLOCKED 或 FAILED，不自动重放可能已到达供应商的请求

#### Scenario: Credential failure
- **WHEN** Worker 无法解析固定 ModelRoute 的 SecretRef
- **THEN** Run 以稳定凭据错误结束，不使用其他租户凭据、发布方凭据或 Fake Runtime

### Requirement: Runtime credentials remain in Worker processes

MySQL 模式下，API SHALL 只保存有租户范围的 RunSnapshot、ObjectStore 输入引用和队列状态，不调用需要 SecretRef 的 Runtime；只有持有当前 MySQL lease/fencing token 的 Run Worker 可以执行成员或 Router Runtime。

#### Scenario: Router and member work use the credentialed Worker
- **WHEN** 团队消息触发 Router 计划或成员 Task
- **THEN** API 返回持久化的 PLANNING/QUEUED 状态，受信 Worker 执行 Runtime，后续查询将 Run 终态恢复为 Orchestration/Task/Attempt/Artifact 状态

#### Scenario: Worker receives a stale or mismatched Run
- **WHEN** Worker 的 engine filter 与 RunSnapshot.engine_name 不匹配，或 Run lease/fencing token 已失效
- **THEN** Worker 不调用 Runtime，且不能覆盖当前 Task/Run 终态

### Requirement: MySQL runtime defaults consistently to DeepSeek Harness
系统 SHALL 在 MySQL/Compose 模式默认装配 DeepSeek Harness，并将同一运行引擎配置用于 API 的 EngineProvider 校验和 Run Worker 执行；Fake 仅在显式配置时作为运行引擎。

#### Scenario: Default MySQL engine
- **WHEN** 运维未设置 `AGENT_PLATFORM_RUNTIME_ENGINE` 并以 MySQL/Compose 模式启动服务
- **THEN** API 与 Run Worker 均使用 DeepSeek Harness，EngineProvider 清单只公布规范 ID `deepseek_harness`

#### Scenario: Explicit offline Fake override
- **WHEN** 运维显式设置 `AGENT_PLATFORM_RUNTIME_ENGINE=fake` 并重启 API 与 Run Worker
- **THEN** 两个服务均使用 Fake Runtime，Profile 清单不把 DeepSeek 标成可运行的原生引擎

### Requirement: DeepSeek Harness uses a canonical provider identity
系统 SHALL 以 `deepseek_harness` 作为新建 ExecutionProfile 的规范 EngineProvider ID，并兼容解析已保存的 `deepseek` 引擎别名。

#### Scenario: Create a canonical DeepSeek profile
- **WHEN** 管理员在 DeepSeek Harness 已注册的租户环境中创建并发布 `engine_name=deepseek_harness` 的 ExecutionProfile
- **THEN** Profile 固定版本可用于后续 Session，且 Provider 选择器只显示一个 DeepSeek Harness 选项

#### Scenario: Execute a legacy profile alias
- **WHEN** 已有运行快照引用 `engine_name=deepseek`
- **THEN** Worker 将该别名解析到同一个已注册 DeepSeek Harness Adapter，不创建第二个 Provider 项

#### Scenario: Selected route credential is unavailable
- **WHEN** DeepSeek Run 的租户 ModelRoute 引用 SecretRef，但 Worker 无法解析对应凭据
- **THEN** Run 以稳定的配置错误结束，不记录密钥明文，也不回退到 Fake Runtime

### Requirement: Worker passes the resolved employee context to the engine
系统 SHALL 使用创建 Run 时固定的员工版本、系统指令、Skill 顺序及文件包摘要、模型路由和有效工具定义构造类型化 Engine Request，不得在执行时重新解析到较新的资源版本。

#### Scenario: Employee resources change after Run submission
- **WHEN** 员工或 Skill 在 Run 入队后发布了新版本
- **THEN** Worker 仍向 Harness 提交该 RunSnapshot 固定的资源版本和摘要

#### Scenario: A tool is outside the resolved allowlist
- **WHEN** Harness 请求当前 RunSnapshot 未允许的工具
- **THEN** Runtime Adapter 拒绝该调用并返回可关联的工具策略错误

### Requirement: Harness configuration and tools are isolated per Run
系统 SHALL 为每个 Run 创建独立 Harness 生命周期，并根据该 RunSnapshot 的固定员工、Skill、模型路由与 MCP Profile 生成独立配置；只向模型暴露 Run allowlist 中的 READ/PREVIEW 工具。

#### Scenario: Two Runs use different employees or tools
- **WHEN** 两个不同员工或不同 allowlist 的 Run 先后或并发执行
- **THEN** 每个 Run 使用独立 Harness 进程和配置 overlay，系统提示、Skill 文件及 MCP tools/list 只包含其固定快照，工具配置不会串到另一 Run

#### Scenario: A tool is removed from the effective allowlist
- **WHEN** 模型尝试调用未包含在该 Run 的员工/Skill/租户/Profile 交集中的工具
- **THEN** 该 Run 的 Stdio proxy 在转发至上游 MCP 前拒绝调用，并记录脱敏策略错误

#### Scenario: A Run finishes or loses its lease
- **WHEN** Run 成功结束、取消、超时或 Session lease 丢失
- **THEN** Worker 关闭该 Run 的 Harness/MCP 子进程并删除临时工具配置；其他 Run 的配置和 Session Home 不受修改

### Requirement: Worker owns the asynchronous engine lifecycle
系统 SHALL 由受控 Worker 领取持久化 Run 并负责 Runtime 生命周期；API 请求处理不得直接启动 Harness 或 MCP 进程。

#### Scenario: Worker claims a queued Run
- **WHEN** Worker 通过有效租约领取 QUEUED Run
- **THEN** Worker 使用 fencing token 调用所选 Runtime Adapter 并把标准事件关联到对应 Session、Run 和 Trace

#### Scenario: Worker loses its lease
- **WHEN** Worker 的租约失效或 fencing token 被更新
- **THEN** Worker 停止提交新的状态，并关闭由该 Worker 管理的 Runtime/MCP 子进程

#### Scenario: A queued Run is cancelled before claim
- **WHEN** Run 提交者在 Worker 领取前请求取消 QUEUED Run
- **THEN** 控制面将 Run 直接标记为 CANCELLED，Worker 不调用 Runtime

#### Scenario: Runtime cancellation cannot be confirmed
- **WHEN** Worker 收到运行中 Run 的取消请求，但 Runtime 不支持取消或不能证明执行已停止
- **THEN** Worker 将 Run 标记为 UNKNOWN，并且不自动重放该 Run

### Requirement: Run isolation is selected from resolved capabilities
当管理员为租户或 Deployment 显式启用按能力自动选择时，系统 SHALL 在创建 Run 前仅依据服务端解析的能力确定执行模式，并在 RunSnapshot 中固定有效模式、选择策略标记和规则版本。

#### Scenario: Pure model conversation uses the restricted Worker
- **WHEN** Run 没有 Workspace、MCP、代码执行或工具副作用，且当前平台策略允许受信 Worker
- **THEN** 系统将 Run 固定为受限 Worker 执行，不申请沙箱额度

#### Scenario: Approved read-only capability uses the restricted Worker
- **WHEN** Run 的全部工具能力都属于平台审核的只读 allowlist，且没有 Workspace、MCP、代码执行或依赖安装
- **THEN** 系统将 Run 固定为受限 Worker 执行并记录审核能力集合

#### Scenario: Client cannot declare trusted capabilities
- **WHEN** 客户端请求体试图声明能力分类、跳过沙箱或覆盖隔离模式
- **THEN** 系统忽略或拒绝客户端声明，并只采用服务端解析结果

#### Scenario: Existing Run keeps its pinned isolation mode
- **WHEN** 租户管理员在 Run 创建后修改自动选择策略
- **THEN** 已创建 Run 继续使用其 RunSnapshot 中固定的有效隔离模式，不随配置更新重新分类

#### Scenario: Automatic classification is unknown or unsupported
- **WHEN** 能力解析失败、Runtime 不支持受信 Worker，或平台隔离下限不允许当前选择
- **THEN** 系统不得降低隔离级别；需要隔离的 Run 使用可用沙箱，否则以稳定错误拒绝执行
