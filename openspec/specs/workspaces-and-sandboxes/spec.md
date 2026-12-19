# workspaces-and-sandboxes Specification

## Purpose

为代码开发、日志查询和运维 Agent 提供按任务选择的执行环境，使 Agent 可以使用临时或持久工作区，同时保护租户、宿主机、凭据和业务系统。

## Requirements

### Requirement: Execution environment is selected by profile
系统 SHALL 通过 WorkspaceProfile 和 SandboxProfile 声明 Agent 是否需要文件、代码仓库、远程数据工具、网络、资源限额和持久化工作区。

#### Scenario: Log agent without files
- **WHEN** 日志 Agent 使用 no-files 环境运行
- **THEN** Agent 只能通过授权的日志 API 或 MCP 工具读取数据

### Requirement: Code workspace is isolated
系统 SHALL 为代码 Run 提供租户和项目范围隔离的工作区，并支持指定仓库、提交、分支、读写权限和产物引用。

#### Scenario: Temporary checkout
- **WHEN** 代码 Agent 运行在临时工作区
- **THEN** 系统从指定提交创建隔离目录，完成后返回 diff 或产物引用并按策略清理

### Requirement: Persistent workspace is controlled
系统 SHALL 对持久工作区记录所有者、项目、配额、生命周期、访问策略和租约，Session 不能访问未授权工作区。

#### Scenario: Cross-project workspace access
- **WHEN** Run 请求挂载其他项目的工作区
- **THEN** SandboxProvider 拒绝挂载并记录授权事件

### Requirement: Host execution is policy constrained
系统 SHALL 通过受控 SandboxProvider、资源限额、网络策略和凭据代理执行不可信任务，不允许任务自行修改宿主执行策略。

#### Scenario: Privileged request
- **WHEN** Agent 请求特权容器、宿主路径或长期凭据
- **THEN** 系统拒绝请求并记录安全事件

### Requirement: Operations actions require capability boundaries
系统 SHALL 将运维操作暴露为范围受限的工具能力，并对重启、扩容、删除和配置变更等动作执行审批或策略检查。

#### Scenario: Read-only operations
- **WHEN** 运维 Agent 查询服务状态和日志
- **THEN** 系统允许读取授权资源但不授予写操作权限

### Requirement: Platform owns environment lifecycle
系统 SHALL 负责工作区和沙箱的创建、授权、租约、配额、凭据注入、停止和回收，并向 Runtime Adapter 提供 opaque environment references。

#### Scenario: Start runtime in a workspace
- **WHEN** Run 需要代码工作区
- **THEN** 平台先创建并授权 Workspace/Sandbox，再把 opaque reference 交给 Runtime Adapter

### Requirement: Runtime owns internal environment operations
系统 SHALL 允许目标 Runtime 在已授权环境内执行其支持的文件、命令和工具操作，但平台不复制 Runtime 的内部 shell、编辑器或文件操作实现。

#### Scenario: Runtime edits code
- **WHEN** Codex 或其他 Runtime 在已授权 workspace 中修改文件
- **THEN** 平台记录事件和产物引用，不重新执行同一文件操作

### Requirement: Environment state is not cross-engine portable
系统 SHALL 将 Runtime 私有 workspace/session state 视为引擎相关资源；切换引擎时必须创建新的 Runtime environment 或明确兼容的适配器迁移。

#### Scenario: Engine switch
- **WHEN** 已有 DeepSeek Session 被切换到 Codex
- **THEN** 平台创建新的 Runtime environment，并保留旧 environment_ref 的历史关联

### Requirement: Single-agent conversations receive isolated file workspaces
系统 SHALL 按已授权的 WorkspaceProfile 为单员工 Conversation 创建租户隔离的 Runtime 工作区，并仅向固定 Session 的 Runtime 提供 opaque 引用和允许的文件操作范围。

#### Scenario: Start a file-enabled employee conversation
- **WHEN** 用户为启用文件工作区的员工创建新 Conversation/Session
- **THEN** 系统创建或恢复该租户和 Conversation 专属工作区，将允许目录传给 Runtime，并在 Run 快照中固定 WorkspaceProfile 版本和授权范围

#### Scenario: Employee has no file workspace permission
- **WHEN** 员工或 Deployment 未启用文件工作区
- **THEN** Runtime 不接收工作区引用或文件写入能力，工作台显示文件能力未启用

#### Scenario: Attempt to access outside the authorized workspace
- **WHEN** Runtime 请求读取或写入工作区根目录之外的路径、符号链接目标或未授权挂载
- **THEN** Provider 拒绝该操作并记录安全事件，不访问宿主路径

#### Scenario: Delete a file in the current conversation workspace
- **WHEN** 用户在当前 Run 明确要求删除指定工作区文件，且该 Deployment 已启用删除权限
- **THEN** 系统只将该工作区中的指定文件移入可恢复 7 天的删除区，不删除 Artifact、已交付文件或其他 Conversation 文件，并记录操作者、Run 和原相对路径

#### Scenario: Restore a deleted workspace file
- **WHEN** 用户在 7 天保留期内明确要求恢复当前 Conversation 删除区中的文件
- **THEN** 员工在写权限和目标路径仍有效时恢复该文件至原相对路径；路径冲突时拒绝覆盖并提示用户选择新名称

#### Scenario: Delete is disabled or targets a protected file
- **WHEN** 删除权限未启用、目标不在当前工作区，或路径为链接/特殊文件
- **THEN** 系统拒绝删除并保留文件内容，显示可理解的权限或路径错误

#### Scenario: Cross-tenant workspace reference
- **WHEN** Run 使用其他租户或其他 Conversation 的 WorkspaceRef
- **THEN** 系统按资源不存在语义拒绝挂载并记录授权拒绝事件

### Requirement: Conversation workspace persistence and cleanup are explicit
系统 SHALL 按 WorkspaceProfile 明确文件工作区的 SESSION 或 CONVERSATION 保留策略、配额、所有者和生命周期，并在 Runtime 环境重建时恢复同一授权工作区内容。

#### Scenario: Continue a conversation with retained files
- **WHEN** 后续 Run 使用同一 Conversation 的 SESSION 或 CONVERSATION 工作区
- **THEN** Runtime 在授权根目录恢复已保存文件，且工作区版本和文件清单进入 Run 快照

#### Scenario: Ephemeral workspace cleanup
- **WHEN** EPHEMERAL 工作区的 Run 完成或超过保留期限
- **THEN** 系统先确认所需 Artifact 已安全保存，再释放工作区并按策略清理临时文件

#### Scenario: Workspace quota exceeded
- **WHEN** 创建或修改文件会超过单文件、总容量或文件数量配额
- **THEN** 系统拒绝超限写入，保留此前已完成文件并向工作台返回可理解的错误状态

#### Scenario: Workspace provider is unavailable
- **WHEN** 工作区创建、恢复、挂载或释放失败
- **THEN** Run 显示稳定失败类别，不静默切换到宿主目录或其他租户工作区

### Requirement: Docker host access is restricted to the Sandbox Controller

本地 Docker Sandbox SHALL 仅允许专用 Sandbox Controller 直接访问 Docker Engine；API、Run Worker 和 Sandbox Runtime MUST NOT 接收 Docker socket、宿主路径、任意容器命令或通用 Docker API。

#### Scenario: Compose starts the local sandbox controller

- **WHEN** 本地 Compose 启动 Docker Sandbox Controller 和 API/Worker
- **THEN** 只有 Controller 获得 Docker socket；Worker/API 通过内部认证的固定 SandboxProvider 协议请求受限操作，沙箱容器没有宿主 socket 或 Worker 数据卷

#### Scenario: Caller requests an operation outside the provider contract

- **WHEN** Worker 或其他调用方尝试提交任意 Docker CLI 参数、命令、镜像、宿主挂载或未授权实例引用
- **THEN** Controller 拒绝请求，Docker Engine 不执行该操作，并返回稳定安全错误

#### Scenario: Caller requests an unapproved Conversation Workspace

- **WHEN** Worker 使用一个有效 Sandbox handle 请求同步未在创建该沙箱时授权的 Workspace ID
- **THEN** Controller 拒绝 Workspace 归档读写，其他 Conversation 的文件不能通过该容器引用读取或覆盖

### Requirement: Local Docker Sandbox Runtime uses an authenticated bounded channel

本地 Docker Provider SHALL 仅在 Controller 健康、服务间认证有效、镜像摘要固定且部署验收打开时报告 Runtime 可用；Runtime IPC 必须保持固定入口、帧大小和执行时限边界。

#### Scenario: Run executes in an attested local Docker sandbox

- **WHEN** Run 策略要求 Docker runc 且 Controller 报告已验收的 Runtime 能力
- **THEN** Worker 通过固定协议请求创建容器、同步已授权 Workspace 并启动镜像内固定 Runtime 入口，Provider 按 Run 时限等待结果

#### Scenario: Controller service authentication fails

- **WHEN** API/Worker 与 Controller 的内部认证缺失、过期或校验失败
- **THEN** Provider 返回 unavailable，禁止创建容器或在 Worker 宿主机执行 Runtime

### Requirement: Model credentials stay in the Run Worker during Controller execution

Sandbox Controller SHALL 只转发无凭据的受限 Runtime/model egress 帧；ModelRoute Secret 仅由 Worker 持有并在当前 Run egress lease 内注入固定上游请求。

#### Scenario: Sandboxed Runtime requests its fixed ModelRoute

- **WHEN** 沙箱 Runtime 通过固定 loopback relay 请求模型
- **THEN** Controller 仅传递有界 IPC 帧，由 Worker 校验固定 Route 后代理请求并注入 Secret；Secret 不进入 Controller 请求体、Docker 配置、沙箱环境变量或文件

### Requirement: Local Docker Controller failure never downgrades execution

系统 SHALL 在 Controller 不健康、操作超时、实例状态未知或结果无法确认时保持 Run 队列等待、稳定失败或 UNKNOWN，并 MUST NOT 回退到 Worker Runtime。

#### Scenario: Controller becomes unavailable before a Run

- **WHEN** 需要沙箱的 Run 无法获得 Controller 健康检查或 Provider 能力证明
- **THEN** Run 以 `SANDBOX_PROVIDER_UNAVAILABLE` 排队或失败，不启动 Worker 本地 Engine

#### Scenario: Runtime result is lost during Controller communication

- **WHEN** Runtime 已启动但 Controller/Worker IPC 在结果确认前中断
- **THEN** Run 标记为 UNKNOWN 或稳定沙箱错误，Controller 按实例租约停止或回收容器，系统不自动重放并且不回退宿主机

### Requirement: Execution isolation policy is configurable and fixed per Run
系统 SHALL 允许有管理权限的操作者为租户或员工 Deployment 配置执行隔离模式、沙箱复用范围、资源并发上限和空闲回收时间，并将解析后的策略版本固定到新 Run。

#### Scenario: Inherit the tenant policy
- **WHEN** Deployment 选择继承默认策略并创建 Run
- **THEN** 平台将当前有效租户策略版本写入 Run 快照，后续默认策略变更不改变该 Run

#### Scenario: Save an authorized override
- **WHEN** 有管理权限的操作者选择已部署且可用的后端并保存覆盖策略
- **THEN** 平台保存覆盖并在页面展示生效范围、复用模式和后端状态

#### Scenario: Read-only member opens policy
- **WHEN** 无运行配置管理权限的成员查看 Deployment 配置
- **THEN** 平台只展示有效策略，不提供保存或启停控制

### Requirement: Worker execution is limited to trusted capabilities
系统 SHALL 仅允许明确列入平台白名单的固定工具/API Run 在 Worker 上无沙箱执行；任意代码、命令、用户文件访问、依赖安装或未审核插件必须使用沙箱或被拒绝。

#### Scenario: Approved read-only tools run on Worker
- **WHEN** Run 仅请求平台审核的固定只读 API，且策略允许 Worker 执行
- **THEN** Worker 通过受限能力代理执行，不启动沙箱且不暴露宿主路径或长期凭据

#### Scenario: Run requests code or user files without a sandbox
- **WHEN** Run 请求执行代码/命令、访问工作区文件或使用未审核插件，但有效策略为 Worker 无沙箱
- **THEN** 平台拒绝该能力或要求改用沙箱，不在 Worker 宿主机执行

### Requirement: Sandbox reuse scope controls Run ordering and isolation
系统 SHALL 支持按用户、按 Conversation 和按 Run 三种沙箱复用范围；复用范围必须与 Conversation 工作区授权边界一致，并通过用户/租户并发配额控制活动沙箱数。

#### Scenario: Reuse one sandbox per user
- **WHEN** 同一用户的不同 Conversation 提交需要沙箱的 Run，且策略为 PER_USER
- **THEN** Run 按用户串行使用该用户沙箱，沙箱会保留并可访问该用户各 Conversation 的工作区子目录和运行状态；系统必须明确提示该共享边界，且其他用户/租户仍不可访问

实现边界：每个 Conversation 的工作区仍保存在独立目录中。PER_USER 仅将当前用户作为参与者的工作区显式加入同一个沙箱，并按 Conversation ID 的不可逆映射分目录；不得把同租户其他用户的工作区加入，也不得把多个 Conversation 的文件合并到一个目录。每次 Run 授权期间可访问这些目录，UI 明确说明可跨对话读写及运行状态共享。

#### Scenario: Isolate sandboxes per Conversation
- **WHEN** 同一用户的不同 Conversation 提交 Run，且策略为 PER_CONVERSATION
- **THEN** 每个 Conversation 使用独立沙箱，不能读取其他 Conversation 的运行状态或工作区

#### Scenario: Create a fresh sandbox per Run
- **WHEN** Conversation 提交 Run，且策略为 PER_RUN
- **THEN** 平台为该 Run 创建独立沙箱，完成后回收沙箱并按 WorkspaceProfile 保留工作区文件

#### Scenario: Serialize writes to one Conversation workspace
- **WHEN** 同一 Conversation 有多个需沙箱的 Run 同时排队
- **THEN** 同一时间最多一个 Run 获得工作区写租约，其余 Run 等待前一 Run 释放租约

### Requirement: Sandbox resources are quota-bound and reclaimed
系统 SHALL 对用户和租户活动沙箱数、CPU、内存、执行时长和空闲保留时间实施策略限制，并在 Run 结束、超时或取消后回收临时执行资源。

#### Scenario: User concurrency limit reached
- **WHEN** 用户活动沙箱数已达到策略上限并提交新 Run
- **THEN** 新 Run 保持排队并展示配额原因，不为该 Run 额外创建沙箱

#### Scenario: Reuse an idle sandbox before its deadline
- **WHEN** 同一策略范围内的新 Run 在空闲回收期限前到达且沙箱健康
- **THEN** 平台按复用策略复用沙箱并仅授予该 Run 的工作区和短期凭据

PER_USER 的“该 Run 工作区”指当前用户作为参与者的全部 Conversation 工作区目录；PER_CONVERSATION 和 PER_RUN 只授权当前 Conversation 工作区。

#### Scenario: Reclaim an expired idle sandbox
- **WHEN** 沙箱超过空闲期限或管理员触发回收
- **THEN** 平台停止进程、撤销 Run 凭据、清除临时状态并销毁沙箱，保留策略要求保留的工作区数据

### Requirement: Unavailable sandbox backends never downgrade execution
系统 SHALL 仅将已部署并通过安全验收的 Provider 标为可用；策略要求沙箱但所选 Provider 不可用时，Run 必须排队或失败，不能回退到 Worker 宿主执行。

#### Scenario: Sandbox provider is unavailable
- **WHEN** Run 要求沙箱而所选 Provider 状态为 unavailable 或创建超时
- **THEN** 平台将 Run 保持排队或以稳定错误失败，不启动宿主机 Runtime

#### Scenario: Tenant requests another tenant's sandbox reference
- **WHEN** Run 或用户 API 请求引用其他租户/Conversation 的工作区或沙箱
- **THEN** 平台按资源不存在语义拒绝请求并记录授权拒绝事件

### Requirement: Automatic isolation keeps side-effecting and unknown work in a sandbox
按能力自动选择 SHALL 只将无副作用模型调用及平台审核的固定只读能力交给受限 Worker；需要访问文件、外部工具或执行变更的能力继续使用已验收沙箱。

#### Scenario: Code or command execution requires a sandbox
- **WHEN** Run 包含代码、Shell、命令执行或依赖安装能力
- **THEN** 系统要求已验收的 SandboxProvider，不允许回退到 Worker 宿主机

#### Scenario: Workspace write requires a sandbox
- **WHEN** Run 挂载 Workspace 或具有任何 Workspace 写入能力
- **THEN** 系统使用符合固定策略和租户范围的沙箱；额度或 Provider 不可用时保持排队或返回稳定错误

#### Scenario: MCP or unapproved tool requires a sandbox
- **WHEN** Run 使用 MCP、非只读工具、未审核工具或能力信息不完整
- **THEN** 系统要求沙箱执行，不把能力缺失解释为安全

#### Scenario: Tenant or platform floor requires stronger isolation
- **WHEN** 自动分类建议受限 Worker，但平台或租户策略要求沙箱
- **THEN** 系统遵守更严格的策略，且不得因自动模式降低隔离级别

#### Scenario: Sandbox is unavailable for a sandbox-required Run
- **WHEN** 自动分类结果需要沙箱且没有符合验收策略的 Provider 可用
- **THEN** 系统不在宿主 Worker 执行该 Run，并返回可理解的 Provider 不可用或等待状态
