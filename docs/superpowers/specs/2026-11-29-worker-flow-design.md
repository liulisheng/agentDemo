# Worker 启动、领取与 MySQL 回写设计

## 目标

把当前 Run Worker 的真实实现整理为一份可交接的中文流程文档，并提供与现有端口一致的最小参考代码，帮助开发者理解进程启动、任务领取、租约续期、Runtime 执行和 MySQL 终态回写。

## 范围

- 覆盖 `agent-platform-run-worker` 的 Compose/CLI 启动入口。
- 覆盖 Run 的 `QUEUED → STARTING → RUNNING → 终态` 状态流转、`SKIP LOCKED`、Session lease、heartbeat 和 fencing token。
- 覆盖用户消息对象校验、Runtime 调用、对象存储结果和 MySQL 索引回写。
- 覆盖失败、取消、租约过期和 UNKNOWN 不重试边界。

## 不在范围内

- 不改变 Worker 状态机、SQL schema、API 合同或 RuntimeAdapter 行为。
- 不新增队列中间件、DolphinScheduler 接入或凭据配置。
- 不制作用户界面，因此不新增 HTML 原型。

## 实现取舍

- 采用“文档 + 现有代码等价参考片段”，避免复制一份不会被生产入口调用的第二套 Worker。
- 参考片段只依赖 `ExecutionRepository`、`ObjectStore` 和 `ControlPlaneService` 的现有接口；生产逻辑继续以 `backend/src/agent_platform/workers/run_worker.py` 为唯一实现。
- 文档中的 SQL 只作为当前仓储行为说明，不新增 migration。

## 验收标准

- 文档包含架构图、时序图、数据模型、状态/API、租户与凭据边界、异常/重试、可观测性、验证命令和验收标准。
- 文档中的启动命令、环境变量、代码路径和状态名称与当前仓库一致。
- 参考代码能通过 Python 语法编译；仓库差异通过 `git diff --check`。
