# Spec Delta

## MODIFIED Requirements

### Requirement: Conversation mode is exposed consistently in the workbench

系统 SHALL 将“数字员工对话”和“团队协作”作为管理台中的独立同级运行入口；“运行工作台”作为轻量入口链接到两种运行方式，不再通过模式切换承载两种 Conversation 工作台。

#### Scenario: Workbench navigation exposes peer entries
- **WHEN** 用户打开管理台导航
- **THEN** 用户可以从与“运行工作台”同级的入口分别打开“数字员工对话”和“团队协作”
- **AND** 当前入口以选中状态标识

#### Scenario: Runtime workbench is a lightweight launcher
- **WHEN** 用户打开“运行工作台”
- **THEN** 页面提供“数字员工对话”和“团队协作”的入口说明与链接，不调用或假设存在统一 Run/Orchestration 聚合列表 API

#### Scenario: Single-agent workbench context
- **WHEN** 用户打开“数字员工对话”
- **THEN** 页面只显示 `SINGLE_AGENT` Conversation、当前数字员工和该模式运行信息，不显示团队任务面板

#### Scenario: Team workbench context
- **WHEN** 用户打开“团队协作”
- **THEN** 页面只显示 `TEAM` Conversation、已发布 TeamVersion 选择器、团队任务和成员活动，不显示单个数字员工选择器
- **AND** 用户可从该页进入团队管理，但不能在运行会话页面编辑或发布 TeamVersion

#### Scenario: Legacy workbench route remains compatible
- **WHEN** 用户打开旧的运行工作台单聊/团队模式路径
- **THEN** 系统将其导航到对应独立入口并保留 Conversation 标识，不改变 Conversation 模式、Session 或历史记录

#### Scenario: Continue as team creates a new Conversation
- **WHEN** 用户选择已发布 TeamVersion 并点击“以团队协作继续”
- **THEN** 系统创建新的 TEAM Conversation，复制用户可见任务摘要和允许复用的 Artifact 引用，并返回 `source_conversation_id`

#### Scenario: Continue without team permission
- **WHEN** 没有团队访问权限的用户点击团队协作入口
- **THEN** 系统返回 403，不创建新 Conversation，不改变原单员工 Conversation
