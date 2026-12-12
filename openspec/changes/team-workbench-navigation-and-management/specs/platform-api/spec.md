# Spec Delta

## ADDED Requirements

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
