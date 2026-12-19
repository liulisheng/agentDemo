# Design

## Context

见 [proposal.md](proposal.md) 与 [spec](specs/personal-sandbox-usage-refresh/spec.md)。API 已分别提供 `max_concurrent_runs_per_user`、`effective_limit`、`user_active_slots` 和 `user_slot_limit`；当前页面的 usage 查询每 10 秒刷新，但偏好查询只在初次加载时请求，保存偏好成功后也未使 usage 查询失效。

## Goals / Non-Goals

**Goals:** 保存成功后立即刷新槽位用量；刷新按钮同步刷新偏好；偏好与用量周期性同步。

**Non-Goals:** 不修改数据库、API 响应、Provider 上限算法、调度槽位，也不把期望并发数直接显示成可用上限。

## 决策

使用 React Query 缓存失效：保存成功后写入新的偏好响应，并失效当前用户 `personal-sandbox-usage` 查询；手动刷新时同时触发偏好、运行列表、排队列表和槽位用量查询。偏好查询增加 10 秒轮询，与 usage 查询周期一致。相比页面状态中复制一份槽位数，这能继续以服务端 `effective_limit` 和 `user_slot_limit` 为准，避免前端重复计算 Provider 额度。

```mermaid
flowchart LR
  U[用户保存偏好] --> API[PUT 并发偏好]
  API -->|偏好值与 effective_limit| Q[更新偏好缓存]
  Q --> I[失效当前用户槽位用量缓存]
  I --> GET[GET sandbox-usage]
  GET --> UI[显示 active slots / user_slot_limit]
  R[用户点击刷新或 10 秒轮询] --> GETP[GET 并发偏好]
  R --> GET
  GETP --> UI
```

### 流程

保存成功后更新偏好查询缓存，再失效槽位用量查询；查询刷新期间保留上次已确认的值。手动刷新并行刷新当前用户的偏好、运行中任务、排队任务和槽位用量。加载/失败状态沿用现有页面状态与重试按钮。

### 数据模型与 API/状态

无数据模型和 API 契约变化。读取 `GET /api/v1/runs/sandbox-concurrency` 和 `GET /api/v1/runs/sandbox-usage`；显示偏好 `max_concurrent_runs_per_user`、有效上限 `effective_limit`、占用数 `user_active_slots` 和服务端上限 `user_slot_limit`。无活动 Run 时占用数显示 0，空闲 SandboxInstance 数仍由独立 `used/idle` 字段表示。

### 权限、安全与租户边界

查询键继续包含认证用户上下文，API 仍从认证身份确定租户和用户；不添加客户端身份字段、不显示其他用户占用。刷新只读取已有汇总，不扩大资源访问。

### 异常、重试、幂等和可观测性

偏好保存沿用现有 PUT 幂等语义。保存失败不失效或伪造 usage 数据，并保留重试路径；用量刷新失败沿用现有警告及重试按钮。React Query 仅记录既有请求错误，不新增 Prompt、凭据或租户数据日志。

### 原型与实现映射

更新 [用户级沙箱并发槽位原型](../../../docs/原型/用户级沙箱并发槽位.html)：演示偏好保存后刷新用量、期望 5/有效 2、活动槽位 0/2、刷新中以及刷新失败重试。React 映射：`MyTasksPage` 的 `saveConcurrency.onSuccess` 失效 usage 查询；`refresh()` 增加 concurrency.refetch；偏好查询增加 10 秒轮询。字段文案沿用“期望并发 Run 槽位”“当前生效上限”“当前 Run 槽位”。

### 迁移和回滚

无需数据库迁移。部署前端静态资源即可；回滚恢复组件与原型文件。后端 API 保持兼容。

## 风险 / 权衡

- [轮询增加少量读取请求] → 偏好和用量均每 10 秒最多一次，只作用于已打开的“我的任务”页面。
- [轮询期间旧值仍短暂可见] → 保存成功后主动失效 usage 缓存，立即开始读取新值；失败时保留最后一次服务端确认值并展示错误提示。

## 验收与验证

- 主流程：保存偏好 5、服务端有效上限 2，成功后摘要显示 0/2。
- 加载/错误/只读/窄屏状态沿用既有原型与布局，不变更权限边界。
- 验证命令：`cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx`、`npm run build`；HTML parser、脚本语法检查及 `git diff --check`。
- 验证结果：页面组件测试 41 项通过；`npm run build` 成功；原型通过 Python HTML parser 和 `node --check`；OpenSpec strict 与 `git diff --check` 通过。Web Docker 镜像重建并健康启动。运行态 API 返回偏好 5、有效上限 2，usage 返回 `user_slot_limit: 2`。
