# Spec Delta

## ADDED Requirements

### Requirement: Team management is separate from team collaboration

系统 SHALL 提供独立的“团队管理”入口维护 Team 草稿与不可变 TeamVersion；团队协作运行页面只使用已发布版本发起和查看 Conversation。

#### Scenario: Manager opens team management
- **WHEN** 具备团队管理权限的用户打开“团队管理”
- **THEN** 页面列出当前租户可管理的团队、最新版本和草稿/已发布状态，并提供查看成员配置的入口

#### Scenario: Manager edits a team draft
- **WHEN** 团队管理员创建团队或编辑未发布草稿
- **THEN** 页面允许配置成员 Deployment、MEMBER/ROUTER/FINALIZER 角色、成员能力与并发、团队并发、编排模式、审批策略和产出物交付策略
- **AND** 保存与发布继续使用现有 Team API、租户校验和 TeamVersion 不可变语义

#### Scenario: Manager inspects member runtime defaults
- **WHEN** 管理员查看团队成员配置
- **THEN** 每名成员显示员工/Deployment 版本、执行 Harness/EngineProvider、绑定的 ModelRoute、该路由的 Provider 与模型名称，以及可确定的配置来源
- **AND** 未绑定模型路由时明确显示未配置状态，不把 Secret 或 SecretRef 明文展示

#### Scenario: Published team is edited
- **WHEN** 团队管理员修改一个已发布团队
- **THEN** 系统要求创建新草稿/版本，不修改已发布 TeamVersion，也不改变绑定该版本的现有 Conversation

#### Scenario: Member views team management without permission
- **WHEN** 没有团队管理权限的成员打开团队管理
- **THEN** 页面仅展示其有权查看的团队与版本摘要，不展示新建、编辑、保存或发布操作

#### Scenario: User starts team collaboration from a published version
- **WHEN** 用户从团队协作工作台选择已发布 TeamVersion 并新建团队 Conversation
- **THEN** Conversation 固定该 TeamVersion 的成员、运行配置和团队策略；草稿、撤销版本或其他租户版本不可选择

#### Scenario: User follows management link from collaboration
- **WHEN** 用户在团队协作页面选择“团队管理”
- **THEN** 系统打开团队管理并保留租户上下文；返回团队协作时保留已选团队 Conversation

### Requirement: Team workbench supports user-supplied plans

系统 SHALL 允许用户选择由 Router 规划或提交自己的执行方案；用户方案由固定 Router 转换为任务 DAG 并执行能力、依赖、成员和租户校验。

#### Scenario: Router-proposed plan awaits confirmation
- **WHEN** 用户选择“交给 Router 规划”并提交需求，且团队版本计划审批策略为 `CONFIRM`
- **THEN** Router 生成并校验任务计划后，编排进入 `AWAITING_PLAN_APPROVAL`，READY 任务在用户确认前不得启动

#### Scenario: Valid user-supplied plan starts directly
- **WHEN** 有操作权限的用户选择“按我的方案执行”并提交方案，且 Router 转换出的任务 DAG 通过全部校验
- **THEN** 用户提交视为对该方案的明确确认，系统不再要求第二次计划确认并自动启动 READY 任务
- **AND** 系统记录计划意图、提交者、计划版本和自动启动事件

#### Scenario: User plan fails validation
- **WHEN** Router 无法把用户方案转换为有效 DAG，或任务引用不属于固定 TeamVersion 的成员、能力不足、依赖成环或违反租户策略
- **THEN** 系统不创建可执行 TaskAttempt，不启动任何任务，并向用户展示可定位的校验失败和继续修改入口

#### Scenario: High-risk tool action remains approval gated
- **WHEN** 用户方案通过计划校验，但成员执行中提出需要审批的高风险工具写操作
- **THEN** 系统仍按既有工具审批流程暂停该动作，用户计划的直接执行授权不得替代工具级审批

### Requirement: Long team plans remain readable without taking over the conversation

系统 SHALL 在团队时间线中以摘要展示长计划，并在独立的可滚动面板中提供完整计划、任务 DAG 和验收信息。

#### Scenario: Open a long Router plan
- **WHEN** 用户在团队时间线点击“查看完整计划”
- **THEN** 系统在独立面板展示完整计划、任务依赖、成员、能力和验收标准，长内容可滚动且不改变时间线顺序

#### Scenario: Long plan panel is keyboard and narrow-screen accessible
- **WHEN** 用户使用键盘或窄屏设备查看长计划
- **THEN** 面板可通过键盘打开/关闭和滚动，标题、关闭和确认操作保持可见，不遮挡租户与权限上下文

### Requirement: Team workbench panes scroll independently

系统 SHALL 将团队对话工作区限制在可用视口高度内，并让对话列表、消息时间线和执行侧栏分别滚动。

#### Scenario: Conversation has a long message history
- **WHEN** 团队 Conversation 的消息时间线超过当前视口高度
- **THEN** 只滚动中间时间线，输入区保持可见，页面整体不随消息数量无限增长

#### Scenario: Team has many conversations and execution details
- **WHEN** 团队对话列表或右侧任务、成员活动、产物内容超过各自面板高度
- **THEN** 对应面板独立滚动，不推动其他面板或改变当前视口布局

#### Scenario: Narrow viewport displays team workbench
- **WHEN** 浏览器进入窄屏布局
- **THEN** 三栏改为纵向分区，每个长列表仍有最大高度和可滚动区域，内容不产生横向页面溢出
