# Proposal

## Why

当前员工时间线把上下文准备、模型处理、工具调用/结果和结果汇总逐条展示，即使对用户没有新增信息也重复标为完成。用户难以从中看出任务进度、实际工具动作和结果，需要把主时间线改为结果导向的进展摘要，并保留可选的执行详情供排障。

## What Changes

- 主时间线只直接展示用户消息、员工答复、需用户处理的审批/失败/取消，以及可理解的实际工具动作和结果摘要。
- 重复的模型步骤、内部上下文步骤和低层事件在主时间线中合并/收起；提供默认关闭的“执行详情”折叠区，查看时间、工具、脱敏结果和稳定错误摘要。
- 执行中状态用单个当前进展摘要表示，完成后保留最终结果，不把每次模型分析轮次伪装为独立业务阶段。
- 更新独立静态 HTML 原型、中文状态说明和组件验收；不改变后端 Trace、事件存储或审批/租户权限。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `conversations-and-channels`：调整工作台主时间线的可见进展与默认收起的执行诊断详情。

## Impact

- 影响 `frontend/src/features/platform/ConversationWorkbench.tsx`、`ConversationWorkbenchPage.tsx` 的 Trace 映射、样式和对应组件测试。
- 新增 `docs/原型/员工对话执行进展.html`，同步更新中文文档。
- 不改 API/数据库，不删 Trace，不改变审批、Viewer 和跨租户授权行为。
