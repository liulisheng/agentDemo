# Spec Delta

## ADDED Requirements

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
