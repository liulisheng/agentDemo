# tool-connectors Specification

## Purpose

为平台统一管理 API、MCP 和 A2A 外部能力，并在不同协议之间提供一致的发现、授权、调用、审批和审计行为。

## Requirements

### Requirement: Tool connector declares a protocol and contract
系统 SHALL 为工具保存稳定名称、版本、协议类型、说明、输入输出 Schema、认证引用、超时、重试和风险策略。

#### Scenario: Register API tool
- **WHEN** 管理员注册带有效 Schema 和认证引用的 API 工具
- **THEN** 系统创建可供 Skill 和数字员工版本引用的工具版本

### Requirement: Tool access is explicitly allowlisted
系统 SHALL 只加载和调用当前部署策略、Skill 版本及租户授权共同允许的工具。

#### Scenario: Tool is not allowlisted
- **WHEN** 模型请求一个未被部署策略允许的工具
- **THEN** 调用被拒绝且不向外部服务发送请求

### Requirement: Tool invocation has a normalized lifecycle
系统 SHALL 为 API、MCP 和 A2A 调用提供统一的请求、运行、成功、失败、取消和未知状态。

#### Scenario: A2A asynchronous task
- **WHEN** A2A 工具返回异步任务引用
- **THEN** 系统记录远程任务状态并允许通过事件或轮询完成对应 Tool Call

### Requirement: Tool input and output are controlled
系统 SHALL 在调用前校验输入 Schema，并在调用后记录结果状态、耗时、错误类别和受控内容引用。

#### Scenario: Invalid tool input
- **WHEN** 输入不满足工具 Schema
- **THEN** 工具 handler 或远端服务不会被调用，Run 收到可追踪的 validation error

### Requirement: High risk tools require approval
系统 SHALL 根据工具风险策略在执行前请求审批，并在没有有效审批时拒绝高风险调用。

#### Scenario: Approval rejected
- **WHEN** 用户拒绝重启服务或修改生产数据等高风险调用
- **THEN** 工具不执行，Run 记录拒绝结果并继续或结束于明确状态

### Requirement: MCP Stdio server profiles are versioned and constrained
系统 SHALL 以租户范围不可变版本保存 MCP Stdio 启动配置、启用工具目录、超时和 schema 摘要；秘密仅以 SecretRef 引用，进程使用参数数组和授权工作目录启动。

#### Scenario: Worker starts a published Stdio profile
- **WHEN** Worker 为 Run 加载 ACTIVE MCP Profile 版本
- **THEN** Worker 使用固定 command、args、working directory 和 SecretRef 启动本机 Stdio 子进程，且不创建网络监听端点

#### Scenario: Discovered tool catalog differs from the profile
- **WHEN** MCP tools/list 返回的工具名称或输入 schema 摘要与已发布 Profile 不一致
- **THEN** 系统拒绝工具调用并要求发布经校验的新 Profile/ToolVersion

### Requirement: MCP tool exposure is limited by the complete authorization set
系统 SHALL 只向模型暴露员工绑定、Skill 精确版本声明、租户策略和 MCP Profile 启用目录共同允许的 READ/PREVIEW 工具；WRITE 工具只能由一次性批准动作执行。

#### Scenario: Model requests a disallowed MCP tool
- **WHEN** 模型请求的工具不在当前 Run 的有效 allowlist 中
- **THEN** 工具网关在发送 MCP 请求前拒绝调用并记录稳定错误类别

#### Scenario: Model requests a write operation
- **WHEN** 当前任务需要创建、发布、启动或调度等 WRITE 操作
- **THEN** 模型只能获得该操作的预览结果，不能直接调用对应 WRITE 工具

### Requirement: Approved MCP writes are bound to one exact preview
系统 SHALL 将一次审批绑定到单个 Run、ToolInvocation、ToolVersion、MCP Profile 版本、参数摘要和预览摘要；仅提交该 Run 的同租户用户可以批准，审批拒绝、过期、已消费或摘要不一致时不得执行写工具。

#### Scenario: User approves the displayed preview
- **WHEN** 提交该 Run 的同租户用户确认仍有效的预览摘要
- **THEN** 系统创建可由 Worker 消费的一次性批准动作，且只允许执行该审批绑定的工具和参数

#### Scenario: A different user attempts to approve
- **WHEN** 不是该 Run 提交者的用户尝试确认审批
- **THEN** 系统拒绝该操作且不排队写工具调用

#### Scenario: Write outcome is unknown
- **WHEN** 写请求可能已到达远端但 Worker 未收到可信结果
- **THEN** 工具调用标记为 UNKNOWN 且不自动重试
