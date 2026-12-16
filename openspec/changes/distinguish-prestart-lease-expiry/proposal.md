# 区分执行前租约过期与远端结果未知

## Why

Worker 租约在 Run 启动前过期会将 Run 收敛为 UNKNOWN，但对话页把所有 UNKNOWN 都提示为“检查 DolphinScheduler 并对账”。未进入 Runtime 的任务没有远端结果需要核对，这条提示会误导用户。

## What Changes

- 在 Run 安全详情中返回 Runtime 开始时间，用于区分执行前和执行后租约过期。
- 对 RUN_LEASE_EXPIRED_RESULT_UNKNOWN 且无 started_at 的 Run 显示“任务未启动”，不要求远端对账。
- 对已开始或启动阶段不明的 UNKNOWN 保留结果待确认提示，不自动重试。
- 更新员工对话错误原型和中文状态说明。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- conversations-and-channels：UNKNOWN 状态按 Run 启动阶段展示正确的对账提示。

## Impact

影响 Run API 摘要、MySQL Run 读取及员工对话状态提示。无表结构变化；started_at 已存在于 runs 表。原型：docs/原型/员工对话失败反馈.html。
