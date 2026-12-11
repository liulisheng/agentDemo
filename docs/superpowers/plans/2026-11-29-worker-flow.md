# Worker 启动、任务领取与 MySQL 回写实施计划

> **For agentic workers:** 本计划在当前会话内逐项执行；步骤使用 checkbox 跟踪。

**Goal:** 将现有 Run Worker 的启动、领取、执行、续租和 MySQL 回写过程整理成中文交接文档，并提供与生产接口一致的最小参考代码。

**Architecture:** 不改变现有 Worker 和数据库实现。新增一份引用 `run_worker.py`、`mysql_execution.py`、`control_plane.py` 和 Compose 配置的中文文档；文档内提供省略非核心分支的等价代码片段，明确其不是第二个生产入口。

**Tech Stack:** Python 3.12、FastAPI、MySQL 8.4/InnoDB、Docker Compose、Mermaid。

**Spec:** `docs/superpowers/specs/2026-11-29-worker-flow-design.md`

## Global Constraints

- 生产 Worker 继续由 `agent-platform-run-worker` 启动，不能在 API 请求线程内启动 Runtime 或 MCP。
- 每次租户读写必须限定 `platform_id + tenant_id`；平台级 claim 返回租户后，后续读写恢复租户范围。
- 结果不确定时只能进入 `UNKNOWN`，不得自动重放。
- 不新增 SQL migration、不写入凭据、不改变既有状态机。
- 公共代码和复杂边界说明使用中文。

## Review Focus

- 多 Worker 并发领取同一队列行时，`SKIP LOCKED` 和 `fencing_token` 必须只产生一个有效持有者。
- 旧 Worker 在租约过期后迟到写回时，MySQL 必须拒绝其状态、Trace 和 Usage 写入。
- 用户消息对象摘要或字节数不匹配时，Runtime 不得被调用，Run 必须为 `FAILED`。
- Runtime 已出站但响应不确定时，Run 必须为 `UNKNOWN` 且不能重新进入 `QUEUED`。
- 成功结果正文放对象存储，MySQL 只写引用和元数据；助手消息索引要与 Run 终态同一事务。

### Task 1: 编写 Worker 流程交接文档

**Files:**
- Create: `docs/Worker启动、任务领取与MySQL回写流程.md`

- [x] 写入启动方式、配置项、组件职责和代码入口。
- [x] 写入 API 入队、MySQL claim、租约/心跳、Runtime 调用、结果回写的 Mermaid 时序图和状态图。
- [x] 写入表字段、租户/凭据边界、异常/幂等/UNKNOWN、可观测性、验证命令和验收标准。
- [x] 写入与当前代码路径对应的最小 Python 参考实现，并标注省略分支。

### Task 2: 文档与参考代码静态校验

**Files:**
- Modify: `docs/Worker启动、任务领取与MySQL回写流程.md`（若校验发现不一致）

- [x] 从 Markdown 提取 Python 代码块并运行 `python -m py_compile`。
- [x] 运行 `git diff --check`，确认无空白错误。
- [x] 对照 `run_worker.py`、`mysql_execution.py`、`control_plane.py` 和 Compose 环境变量逐项核对。
