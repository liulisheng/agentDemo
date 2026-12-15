# Proposal

## Why

员工对话工作台只显示当前 Conversation 的最新 Run 状态；用户在多个对话间切换时，看不到自己有哪些 Run 仍在排队，也无法从统一入口取消不再需要的排队任务。当前沙箱配额和复用策略可能让 Run 等待较久，因此用户需要明确看到排队项、所属对话、等待时间和可取消状态。

## What Changes

- 新增“我的排队任务”入口，聚合当前登录用户在所有单员工 Conversation/Session 中仍处于 `QUEUED` 的 Run。
- 新增按当前 platform、tenant 和 `submitted_by_user_id` 授权的分页查询；只返回安全摘要，不返回 Prompt、消息正文、结果正文或 Secret 引用。
- 在工作台中提供队列加载、空、错误、刷新、取消确认和取消完成状态；取消复用现有 Run 提交者校验，并正确反馈 Worker 已领取 Run 的竞态。
- 团队 Orchestration 和成员 Task 的队列/取消语义不纳入本期；不新增数据库表或字段，只增加队列查询索引的向前 migration。

## Capabilities

### New Capabilities

- `run-queue`: 查询当前用户的单员工排队 Run，并在工作台查看、取消和恢复该队列。

### Modified Capabilities

无。队列可见性和操作权限作为独立能力描述，不改变已有 Conversation 历史或团队编排状态规则。

## Impact

- Backend：新增个人 QUEUED Run 列表 API、应用服务和 ExecutionRepository/MySQL 查询；复用现有 `POST /api/v1/runs/{run_id}/cancel`。
- Frontend：员工对话工作台队列入口、计数、分页列表、取消确认和请求状态；补充 API client 与组件/API 测试。
- Data：使用现有 `runs`、`sessions`、Conversation 和员工目录数据；仅新增个人队列查询覆盖索引的向前 migration，不新增表或字段。
- Docs/Prototype：更新中文 API/状态说明和验证记录，新增 `docs/原型/我的排队任务.html`。静态原型沿用员工对话工作区既有视觉令牌。
- 本期验收：用户只能看到自己的单员工排队 Run；取消成功后不再被 Worker 领取；队列读取失败、空状态和取消竞态均有明确反馈。
