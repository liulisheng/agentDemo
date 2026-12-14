# Spec Delta

## ADDED Requirements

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
