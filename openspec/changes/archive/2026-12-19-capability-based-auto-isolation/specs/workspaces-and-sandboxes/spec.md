# Spec Delta

## ADDED Requirements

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
