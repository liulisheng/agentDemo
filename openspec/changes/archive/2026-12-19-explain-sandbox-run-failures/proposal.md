# Proposal

## Why

沙箱 Provider 不可用时，Run 会以 `SANDBOX_PROVIDER_UNAVAILABLE` 安全失败且不会回退 Worker，但员工对话页目前只显示“执行失败”。这种失败可能没有任何 Trace span，用户无法判断任务是否执行、为什么失败或该找谁处理。

## What Changes

- 在员工对话时间线中，根据 Run 的稳定 `error_category` 显示脱敏的失败原因、执行阶段和下一步建议；即使 Trace 为空也显示。
- 为沙箱 Provider 不可用、沙箱能力不支持、模型配置不可用等已知类别提供中文说明；未知类别显示通用安全提示。
- 保留当前状态标签与可折叠运行日志；不展示原始异常、凭据、模型响应或宿主路径。
- 添加独立静态原型 `docs/原型/员工对话失败反馈.html`，与现有员工对话进展原型和 React 工作台保持一致。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `conversations-and-channels`：扩展员工工作台的 Run 失败展示，要求即使没有 Trace 也给出安全、可操作的失败解释。

## Impact

- Frontend：`ConversationWorkbenchPage` 将已返回的 `RunDetails.error_category` 映射为用户文案并加入对话时间线；不新增 API 字段。
- Tests：覆盖沙箱不可用、已知配置错误、未知错误类别及空 Trace 场景。
- Docs/prototype：新增中文失败态原型和设计说明；不改变沙箱 Provider 可用性、调度策略或自动重试行为。
