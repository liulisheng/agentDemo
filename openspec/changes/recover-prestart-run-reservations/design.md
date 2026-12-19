# Design

## Context

见 [proposal.md](proposal.md) 和 [spec](specs/prestart-run-resource-recovery/spec.md)。当前一次用户预启动失败可令 Run 重回 QUEUED，但某些异常路径没有清理已获取的 Workspace 租约；另有空槽位回收代码假设 Sandbox 一定没有旧式 current Run lease。

## Goals / Non-Goals

**Goals:** 按 owner Run、Worker、fencing token 清理本次部分成功的预留；空槽位冲突成为可排队结果；让已过期宿主通过现有 Worker reclaimer 收敛。

**Non-Goals:** 不自动重放 Runtime 已启动或 UNKNOWN 的 Run；不直接修改数据库内容；不新增 API 或 SQL migration。

## Decisions

- 将 `start_concurrent_slot` 的可重试异常边界包在 Workspace 预留清理中；Workspace service 仅释放本 Run 当前 fencing token 的 leases。
- MySQL `idle_host_if_empty` 读取 current Run/Worker lease。发现仍存在 owner 时返回 RUNNING，不写 IDLE/STOPPING。
- `claim_execution_slot` 单独传入 Run submitter ID；Worker identity 继续用于租约、审计与 fencing，不用于个人偏好行或 owner hash。
- 排队/异常路径不更改其他活动 slot；过期旧宿主由现有 fencing reclaimer 在租约过期后停止。
- `docker exec` 入口不直接调用 `setsid()`；Python 固定入口派生 `start_new_session` 子进程，子进程才发布 PID/active 标记并接管 Runtime stdin/stdout 帧。父进程等待并原样返回子进程退出码。
- 每 Run 的 native-cache 使用容器内已显式挂载为 exec 的 `/run/native-cache` 子目录并传入 Harness 子进程，`/tmp` 仍为 noexec。Remote Controller 与直接 Docker Provider 使用同一 Run cache 路径，不附加额外目录层级。

```mermaid
sequenceDiagram
  participant W as Run Worker
  participant C as Control Plane
  participant DB as MySQL
  participant S as Sandbox Provider
  W->>C: 准备 Run
  C->>DB: 取得当前 Run 的 Workspace lease
  C->>DB: 领取用户 slot
  alt slot 已满
    DB-->>C: claim 为空
    C->>DB: 释放本 Run 已取得的 Workspace lease
    C-->>W: 返回 QUEUED / 等待槽位
  else 仓储异常
    C->>DB: 按 Run/Worker/fence 清理部分 Workspace lease
    C-->>W: 返回可恢复预启动状态
  end
  Note over W,DB: 过期 owner lease 由 Worker fencing reclaimer 收敛
```

### 数据模型、API 和状态

无数据表或 API 变化。状态仍使用现有 QUEUED/STARTING/RUNNING/UNKNOWN 及 `WORKSPACE_SCOPE_BUSY`、`SANDBOX_SLOT_LIMIT_REACHED` 等稳定等待原因。

### 权限与异常边界

Workspace 清理必须匹配平台、租户、Workspace、Run、Worker、fencing token。沙箱停止未确认时保留 Sandbox quota；不因恢复队列而重放 UNKNOWN Run。审计维持现有稳定错误类别，不记录 Prompt 或凭据。

### 原型与实现映射

更新 [并发槽位原型](../../../docs/原型/用户级沙箱并发槽位.html)，补充等待工作区释放、槽位等待、预启动失败后重试和 Runtime 未启动状态。实现对应 `ControlPlaneService.prepare_claimed_sandbox`、`MySqlSandboxExecutionSlotRepository.idle_host_if_empty` 及 Workspace fencing repository。

### 迁移、回滚与验证

无需 schema migration。部署回滚只需恢复服务代码；异常时保留 UNKNOWN/Sandbox quota，不执行人工 SQL 清理。验证包含 ControlPlane 异常清理单测、MySQL Workspace/slot lease 集成、Run Worker 队列和 Docker 状态检查。

## Risks / Trade-offs

- [过早释放 Workspace lease] → 仅释放当前 Worker 持有且仍匹配 fencing token 的部分租约；无法确认时保留 lease 等待过期。
- [旧式 RUNNING lease 尚未到期] → 不擅自停止或清空；保持队列等待到期 fencing reclaimer 接管。

## 验证记录

实施前发现 QUEUED Run 遗留 Sandbox/Workspace lease，以及 Runtime 返回 UNKNOWN。Worker identity 被误用于 slot owner hash，造成个人偏好不一致；Docker exec 入口直接调用 `setsid()` 又因入口已是进程组 leader 而失败；修复进程组后，Remote Controller 的 Run native-cache 路径多拼一层，导致 `TransportClosedError`。以上问题现已修复。聚焦后端单测 33 项通过、MySQL disposable 集成 5 项通过；直接 Docker host/slot Runtime opt-in 2 项和 Remote Controller slot Runtime opt-in 1 项通过，模型出站请求及 Runtime 结果帧正常。当前本地数据库 QUEUED Run、活动 Workspace lease、活动 slot 和活动 Sandbox 均为 0；原有 UNKNOWN Run 不自动重放。最近两个 UNKNOWN Run 已各生成一个 READY `random_content.txt` Artifact 及对应 Workspace 文件，均无 usage ledger；是否有模型侧副作用无法仅凭本地台账确认。Worker/backend/Controller/Runtime 镜像已重建并健康重启；backend 本地构建使用依赖已安装镜像覆盖源码，标准 backend 依赖下载仍待验证。
