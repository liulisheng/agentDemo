# agent-team-orchestration Specification

## ADDED Requirements

### Requirement: Team reasoning chains preserve child Run ownership

系统 SHALL 将 Router、成员和 Finalizer 的思考链绑定到各自的子 Run，并在团队工作台按角色、成员、Task 和 Run 独立展示。

#### Scenario: Participant inspects a team task

- **WHEN** 用户有权访问 TEAM Conversation 并打开某个 Task
- **THEN** 工作台展示该 Task 的结构化阶段、成员和思考链状态；点击后只读取对应子 Run 的脱敏正文

#### Scenario: Router and member chains are distinct

- **WHEN** Router 已生成计划且成员正在执行
- **THEN** Router 思考链和成员思考链分别显示，系统不把两个 Agent 的 sequence 合并成一条正文

#### Scenario: Team child Run is unauthorized

- **WHEN** 用户无权访问 TEAM Conversation 或请求其他租户子 Run
- **THEN** API 返回资源不存在语义，不返回成员姓名、Run 标识或思考正文

### Requirement: Team reasoning failure does not change orchestration outcome

系统 SHALL 将单个子 Run 的思考链捕获失败、截断、过期和删除与 Task/Orchestration 状态分离。

#### Scenario: Member reasoning capture fails

- **WHEN** 成员 Runtime 完成但思考链对象上传失败
- **THEN** 成员 Task 仍按 Runtime 结果推进，工作台显示结构化阶段和 `UNAVAILABLE` 调试状态

#### Scenario: Team reasoning payload expires

- **WHEN** 某个子 Run 思考链超过保留期限
- **THEN** 该成员的正文不可读，其他成员正文、Task 状态、Artifact 和最终汇总仍可读取
