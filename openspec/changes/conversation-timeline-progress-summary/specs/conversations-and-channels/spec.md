# Spec Delta

## MODIFIED Requirements

### Requirement: Workbench distinguishes internal execution events

系统 SHALL 在员工工作台主时间线清楚呈现用户消息、员工答复、实际工具动作/有用结果摘要和需用户处理的审批或失败；重复的 Runtime/Model 内部阶段 SHALL 合并或默认收起。工作台 SHALL 提供默认收起且明确标注“排查用途”的“运行日志”入口，按时间顺序显示脱敏内部步骤；不得将包含会话消息的时间跨度标成 Run 执行耗时。

#### Scenario: Hide repetitive model phases by default
- **WHEN** 一个 Run 含多个上下文准备、模型处理或结果汇总内部事件，但没有不同的用户可理解结果
- **THEN** 主时间线不逐条显示这些重复阶段，以单个有意义的当前进展/最终答复呈现，并提供带事件数的折叠“执行详情”入口

#### Scenario: Hide implementation details by default
- **WHEN** 一个 Run 含有多个 Harness Runtime/Model 内部事件
- **THEN** 主时间线显示用户可理解的消息、有效工具活动和最终答复，并提供包含内部事件数量的默认折叠入口

#### Scenario: Show a useful tool action and result summary
- **WHEN** Run 调用 DolphinScheduler 或其他受控工具并获得有用结果
- **THEN** 主时间线用工具可识别名称、简短动作/结果摘要和成功状态展示，不重复渲染底层 request/result/model 事件

#### Scenario: Keep actionable failure and approval visible
- **WHEN** Run 发生需要用户决定的审批、失败、取消或不确定结果
- **THEN** 主时间线直接展示稳定状态和用户可采取的下一步，不将其隐藏在执行详情中

#### Scenario: Inspect internal event details
- **WHEN** 用户主动展开“运行日志”
- **THEN** 系统按时间顺序显示内部步骤的中文含义、工具名、状态、时间和脱敏错误/结果摘要，并保留必要的原始事件类型用于诊断

#### Scenario: Understand diagnostic logs
- **WHEN** 用户查看“运行日志”入口
- **THEN** 系统说明这些记录主要用于故障排查、正常使用无需查看；重复记录不表示重复执行任务

#### Scenario: Run status reflects the latest Run state
- **WHEN** Run 的 Trace 根事件仍记录启动时的 `running`，而 Run 查询已返回终态
- **THEN** 执行详情中的“任务运行状态”显示当前 Run 查询的终态；不得把历史启动状态显示为“进行中”

#### Scenario: Execution details respect conversation authorization
- **WHEN** 用户没有当前 Conversation 的参与者读取权限
- **THEN** 系统不返回主时间线和执行详情；有权 Viewer 可查看脱敏只读详情但不能获得写入控件

#### Scenario: Loading or failed trace query
- **WHEN** Trace/执行详情仍在加载或查询失败
- **THEN** 工作台显示可重试状态，不伪造工具成功记录，已加载的用户消息和最终答复继续可见
