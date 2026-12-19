# Spec Delta

## MODIFIED Requirements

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
