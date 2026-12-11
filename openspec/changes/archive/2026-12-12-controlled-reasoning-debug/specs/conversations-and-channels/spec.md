# conversations-and-channels Specification

## MODIFIED Requirements

### Requirement: Workbench displays answer strategy and runtime phases

系统 SHALL 在员工对话和团队协作工作台主时间线中显示思考、上下文准备、任务拆解、工具、审批、结果汇总和答复等结构化阶段；同时允许有权用户查看其授权范围内的脱敏思考链。

#### Scenario: Participant reads employee reasoning chain

- **WHEN** 用户是员工 Conversation 的创建者或参与者，且该 Run 有可用思考链
- **THEN** 工作台显示结构化阶段，并提供“查看思考链”入口；读取内容为 `USER_SAFE`，按服务端 sequence 和本地时间展示

#### Scenario: Participant explicitly opens the reasoning chain

- **WHEN** 页面显示“查看思考链”入口但用户尚未点击
- **THEN** 工作台不请求正文、不产生思考链读取审计；点击后才读取正文，收起面板后停止轮询

#### Scenario: Participant reads team reasoning chain

- **WHEN** 用户有权访问 TEAM Conversation，且 Router、成员或 Finalizer 子 Run 有思考链
- **THEN** 工作台按角色和子 Run 分开展示结构化阶段，并提供对应的脱敏思考链入口，不混合不同 Agent 的正文

#### Scenario: Raw reasoning is unavailable

- **WHEN** 策略关闭、引擎不提供正文、捕获失败、正文已过期或已删除
- **THEN** 工作台保留结构化阶段，并显示对应的 `DISABLED`、`UNAVAILABLE`、`EXPIRED` 或 `DELETED` 状态

#### Scenario: Unauthorized participant reads reasoning chain

- **WHEN** 用户不是 Conversation 参与者、无权读取团队子 Run 或请求其他租户 Run
- **THEN** API 按资源不存在处理，工作台不展示正文或对象引用

#### Scenario: Deep thinking run is displayed
- **WHEN** Run 使用深度思考、高推理强度和标准答复策略
- **THEN** 工作台显示这些策略摘要，并按顺序显示“思考中”“调用工具”“生成答复”等阶段

#### Scenario: Raw reasoning is not displayed
- **WHEN** Runtime 产生内部思考内容
- **THEN** 工作台只显示阶段、状态和安全摘要，不显示原始思考链或隐藏 Prompt

#### Scenario: Strategy changes after Session creation
- **WHEN** 管理员修改 Deployment 默认回答策略后打开旧 Conversation
- **THEN** 工作台继续显示旧 Session/Run 的固定策略，并提示新配置只对新 Session 生效

## ADDED Requirements

### Requirement: Administrator debugging is explicit and separate

系统 SHALL 为当前租户 owner/admin 提供思考链策略、Run 思考链读取和提前删除入口；这些入口与普通消息、Trace、Usage 和用户答复保持独立。

#### Scenario: Administrator opens reasoning debug panel

- **WHEN** owner/admin 在员工或团队工作台打开一个有权 Run
- **THEN** 工作台显示 `ADMIN_DEBUG` 调试面板、脱敏版本、来源引擎、状态、截断信息和保留期限

#### Scenario: Member cannot see administrator controls

- **WHEN** 普通成员打开工作台或运行配置
- **THEN** 页面隐藏策略写入口、管理员调试标识和删除按钮，但仍显示其有权 Conversation 的 `USER_SAFE` 思考链入口

#### Scenario: Administrator deletes chain

- **WHEN** owner/admin 确认删除思考链
- **THEN** UI 显示成功或可重试错误，正文不可读取，Conversation、Message、Run、Trace 和 Usage 不被删除

### Requirement: Workbench states remain understandable

系统 SHALL 为普通用户和管理员分别提供加载、空、成功、失败、截断、过期、只读和引擎不支持状态，并沿用既有工作台视觉令牌和响应式断点。

#### Scenario: Narrow screen displays reasoning panel

- **WHEN** 浏览器宽度小于既有工作台窄屏断点
- **THEN** 三栏布局按既有顺序堆叠，思考链面板可滚动、可键盘操作且不隐藏租户上下文和权限提示
