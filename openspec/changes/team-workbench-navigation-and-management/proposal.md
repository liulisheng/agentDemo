# Proposal

## Why

当前数字员工单聊与团队协作共用运行工作台的模式切换，团队配置又藏在团队协作页面的弹窗中，导致运行、协作和配置职责不清。将入口提升为并列导航，并提供独立团队管理与配置页面，可以让操作者直接进入对应场景，也让团队管理员在不打断运行的情况下维护可发布的团队版本。

## What Changes

- 将“运行工作台”“数字员工对话”“团队协作”设为管理台同级主导航；运行工作台作为轻量入口页链接到两种运行方式，单聊和团队 Conversation 各自进入独立页面。
- 将现有“数字员工”管理入口改名为“数字员工管理”，避免与数字员工对话混淆。
- 新增“团队管理”同级管理入口，提供团队列表、草稿/已发布版本、团队详情和配置工作流。
- 将团队创建、成员 Deployment/角色/能力、Router/Finalizer、并发、编排/审批/交付策略和版本发布从运行协作页集中到团队管理；团队协作页保留已发布 TeamVersion 选择、团队对话、计划确认、任务、活动、Worker Pool 和产物操作，并提供“管理团队”跳转。
- 团队成员配置明确展示该员工的执行 Harness/EngineProvider、绑定的 ModelRoute、路由实际指向的 Provider/模型名称和配置来源，且不显示凭据。
- 在团队任务提交中提供“交给 Router 规划”和“按我的方案执行”两种意图；用户方案由 Router 转成任务 DAG，校验通过后自动启动，不再要求二次计划确认；长计划以摘要展示并可在独立滚动面板查看全文。
- 复用现有 Team、TeamVersion、Team API 和权限；团队 turn 请求增加可选计划意图字段，不新增数据库表或独立 API endpoint。
- 本期只调整管理台导航、页面边界和团队配置入口；Git 仓库、worktree、代码 diff/提交/PR 不在范围内。

## Capabilities

### New Capabilities

无。团队版本、配置和编排能力已由现有规格覆盖。

### Modified Capabilities

- `conversations-and-channels`：将单员工对话与团队协作从同一工作台模式切换改为独立同级入口，同时保持 Conversation 模式隔离和历史兼容。
- `agent-team-orchestration`：增加独立团队管理/配置页面与运行协作页面的职责边界，规定配置权限、TeamVersion 发布和只读/无团队状态。
- `platform-api`：团队 turn 支持显式计划意图，并将计划模式纳入幂等冲突判断和事件审计。

## Impact

- 前端路由与导航：`frontend/src/App.tsx`、`frontend/src/features/management/ManagementLayout.tsx`。
- 单员工与团队运行工作台：`ConversationWorkbenchPage.tsx`、`ConversationWorkbench.tsx`、`TeamWorkbench.tsx`。
- 团队管理：新增团队列表/详情页面，复用现有 Team API、配置对话框逻辑和权限上下文。
- 文档与原型：更新工作台信息架构，新增独立团队协作与团队管理 HTML 原型。
- 后端 API、MySQL Schema 和 Runtime 执行协议预期不变；若实现发现必须新增接口，需先扩展本 Change 的设计、规格和任务。
