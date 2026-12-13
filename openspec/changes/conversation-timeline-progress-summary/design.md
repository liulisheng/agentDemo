# Design

## Context

参见 proposal 和 `conversations-and-channels` delta。当前 Container 已将 `event.internal` 放入“执行详情”，但部分 Harness `Model`、工具和 Runtime 事件由 `mapTrace` 映射成普通 `run/tool` TimelineEvent，因而直接显示“模型处理”“工具结果”等低价值逐条状态。现有测试依赖这些分类与事件顺序。

## Goals / Non-Goals

**Goals:**

- 让用户优先看到任务摘要、有效工具动作、需处理异常和员工答复。
- 归并同一轮重复模型阶段；给管理员/参与者提供默认收起的、可按时间排查的执行详情。
- 保留脱敏信息、租户边界、审批、取消和 UNKNOWN 状态语义。

**Non-Goals:**

- 不更改后端 Trace schema、持久事件、Worker 或供应商事件采集。
- 不删除原始事件，不将详细错误或工具参数直接展示在主时间线。
- 不改 Artifact、会话文件、审批的独立功能。

## Decisions

### 1. 在前端映射层对用户进展分类

检查 `ConversationWorkbenchPage.tsx` 的 `mapTrace`、事件标签生成与 `ConversationWorkbench` 的两类 Timeline 渲染。使用稳定 event_type/span_type/status 将事件归到：

| 分类 | 主时间线 | 执行详情 |
|---|---|---|
| USER/ASSISTANT | 展示原消息 | 同步可见 |
| 活跃工具调用 | 工具名称 + “正在执行” | 精确时间和脱敏事件 |
| 成功工具调用 | 展示一个工具动作/结果摘要；同一 tool_call_id 的 call/result 合并 | call、result 各保留一行 |
| Model/Runtime 阶段 | 不逐条展示；运行期间合并成“正在处理任务”摘要 | 原始脱敏事件顺序完整保留 |
| 审批/失败/取消/UNKNOWN | 主时间线直接展示状态、原因摘要或下一步 | 可展开详细事件 |

不把模型内部多次请求数作为“多个任务阶段”。基于当前 Run 的 event_type/status 和 `tool_call_id` 分组；没有稳定调用 ID 时只对明确成对的 tool call/result 做保守相邻归并，无法确定关联的事件保留在详情。

```mermaid
flowchart LR
  Trace[Run Trace events] --> Map[mapTrace 分类与 call/result 归并]
  Map --> User[USER/ASSISTANT 消息]
  Map --> Progress[主时间线有效进展摘要]
  Map --> Details[默认折叠执行详情]
  Map --> Action[审批/失败/取消/UNKNOWN 始终可见]
```

### 2. 主视图展示任务结果和必要的过程

运行中时若当前 Run 尚无可理解的工具活动，展示单条实时状态“员工正在处理任务…”，使用已有 Run polling 更新，不额外增加轮询。工具成功时主视图显示如“查询 DolphinScheduler 工作流状态 · 成功”，可附简短脱敏结果摘要；重复的模型处理事件合并，不在每个模型事件旁显示“已完成”。结果/答复仍保留独立消息。

详情默认闭合，标题显示事件总数和 Trace 时间跨度。展开后按服务端 sequence 顺序呈现中文事件标签、状态、时间和安全摘要；标签、状态、摘要完全相同的重复内部事件合并为一行并标“重复 N 次”。事件标签、状态、时间使用固定网格列，状态使用统一宽度居中显示；窄屏将时间移到第二行，避免“已完成”“进行中”等不同长度的状态造成列错位。已知事件类型码不默认显示；只有无法翻译的未知事件保留原始类型作为诊断标识。摘要只使用前端可展示的脱敏属性和 result digest，不读取工具正文。

### 3. 关键状态不能藏到详情

AWAITING_APPROVAL、FAILED、CANCELLED、UNKNOWN、用户可操作的审批和明确的工具失败摘要保持主时间线可见。失败消息使用稳定错误类别的中文说明，缺少安全可展示摘要时显示“工具执行失败，请展开执行详情查看安全摘要”，不输出原始参数、Secret 或 host path。DETAIL 只读，权限沿用 Conversation participant 查询授权。

### 4. API、数据模型、权限和凭据

不增加 API、数据库表或字段。继续使用 `GET /runs/{id}/trace` 和 `RunDetails` 当前载荷；`mapTrace` 是唯一新增展示归并层。执行详情复用相同已授权 Trace，Viewer 没有额外权限，租户隔离仍由服务端 enforce。不得向 UI 新增原始 prompt、tool arguments、SecretRef、absolute path 或 object_ref。

### 5. 状态、错误、重试和幂等

```mermaid
stateDiagram-v2
  [*] --> RunningSummary
  RunningSummary --> ToolProgress: 实际工具开始
  ToolProgress --> ToolProgress: 其他有效工具动作
  ToolProgress --> Success: Run 成功
  ToolProgress --> NeedsAction: 审批/失败/取消/UNKNOWN
  RunningSummary --> NeedsAction: 审批/失败/取消/UNKNOWN
  RunningSummary --> DetailsOpen: 用户展开执行详情
  ToolProgress --> DetailsOpen: 用户展开执行详情
```

事件重新获取时以现有 `event.id` 去重，工具合并只在当前 run_id/trace 中生效。Trace 根 Run span 是启动时写入的快照，其 `running` 不会被回写；映射该根事件时以 `GET /runs/{id}` 当前状态为权威，终态 Run 不再显示“进行中”。Trace loading/error 继续显示可重试状态；合并/分类异常不得阻止普通消息、最终答复和关键失败状态展示。事件顺序不稳定或关键字段缺失时原样收于详情并降级显示，不伪造成功。

### 6. 可观测性、迁移和回滚

无服务端改动和数据迁移。React 测试验证归并结果即可，不把模型/工具事件写回服务端。可回滚为旧 Web 镜像；Trace 数据和 API 兼容。

### 7. 原型映射

原型：`docs/原型/员工对话执行进展.html`。实现映射：

| 原型 | React 实现 | 验收 |
|---|---|---|
| 结果摘要 | 最新员工答复下的单条交付摘要卡；文件入口沿用右侧会话文件区 | 显示结果/文件数；不把整个会话消息跨度误标为 Run 耗时，也不把文件重复列入时间线 |
| 有用工具动作 | 主时间线工具摘要 | 展示名称、动作、状态和有用结果 |
| 运行日志折叠区 | Timeline `<details>` | 默认收起，明确标为排查用途；可按时间看脱敏记录 |
| 执行详情字段列 | `.workbench-internal-meta` 固定网格：步骤、状态、时间；窄屏时间换行 | “已完成/进行中”等状态对齐，窄屏不横向溢出 |
| 失败/审批 | 主时间线告警/审批面板 | 即使详情闭合仍可见和操作 |
| 只读 Run 快照 | 原有右栏 | 不改变员工/Run/工具权限 |

### 8. 验证范围

- 已观察现有 `mapTrace` 和 `ConversationWorkbench` 的 USER/ASSISTANT/tool/run/internal 映射及折叠行为。
- 原型使用演示数据；HTML parser 与脚本检查在原型交付时运行。
- 实施中验证模型阶段归并、工具 call/result 成对归并、关键失败/审批可见、执行详情默认收起、长详情滚动、加载/错误/Viewer 和窄屏。
- 定向页面验收已验证重复模型阶段只在执行详情可见、配对工具结果被收敛成单条主线动作、失败工具动作保持主线可见、摘要中不出现 result SHA-256；运行中且没有工具动作时仅显示一条状态摘要。
- 在 1440px 桌面和 390px 窄屏检查实际页面布局与可访问性；OpenSpec 原型验收文件和线上工作台使用同一进展语义。
- 映射实现的关联合约为 `tool_call_id`/`call_id`；配对工具结果不重复显示为第二个主时间线事件，失败状态附在主工具动作上，详情保留原始调用/结果事件并不显示 digest 或参数。
- 本地原型不是生产 Trace 运行的验证；生产 API/数据不变。

## Risks / Trade-offs

- [工具事件关联字段缺失] → 不猜测配对；保留详情中的原始顺序，主时间线仅摘要明确的动作。
- [重复事件合并可能掩盖真正重试] → 仅将标签、状态、摘要、事件类型完全相同的内部事件分组，并显示重复次数；不同结果、不同状态或不同事件类型不合并。
- [折叠详情中出现不安全字段] → 复用 `mapTrace` 脱敏字段构造；测试断言 secret、tool arguments 和路径未出现。
- [隐藏必要进度] → 审批、失败、取消、UNKNOWN 始终主视图可见；详情条数和错误类别可提示诊断入口。

## Migration Plan

1. 更新原型和中文流程文档。
2. 更新 `mapTrace` 及工作台展示并增加组件测试。
3. 定向测试、生产构建、原型检查后发布 Web。
4. 回滚部署上一 Web 镜像，无数据回滚。

## Validation Commands

```bash
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx --reporter=dot)
(cd frontend && npm run build)
openspec validate conversation-timeline-progress-summary --strict
git diff --check
```
