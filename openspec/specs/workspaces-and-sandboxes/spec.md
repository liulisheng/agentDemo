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
