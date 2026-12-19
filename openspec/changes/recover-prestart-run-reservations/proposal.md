# Proposal

## Why

多个员工对话长时间停在排队状态。现态显示一个已回到 QUEUED 的预启动 Run 仍占用 PER_USER Sandbox 租约及多个 Workspace 租约，导致其他 Run 收到 `WORKSPACE_SCOPE_BUSY`，Worker 处理异常后仍反复重试。

## What Changes

- 沙箱准备阶段遇到槽位冲突或数据库异常时，按当前 Run 的租约安全释放其 Workspace 预留；无法确认释放时将 Run/租约保持可恢复状态，不覆盖其他 Run 的租约。
- 空槽位回收遇到仍被 legacy Run 租约持有的宿主时返回“宿主仍运行”，不将其误当空闲宿主并抛出异常。
- 逐 Run 槽位额度使用 Run 已认证提交者，而不是领取 Run 的 Worker ID，避免 Worker identity 绕过个人偏好或使用默认额度。
- 同容器 Runtime 槽位由固定入口派生可取消的独立 session leader 子进程，并让 Remote Controller 传递准确的 Run native-cache 路径，确保结果帧正常返回，不因进程组初始化或 Controller 环境差异误报 UNKNOWN。
- 过期的预启动 Sandbox 租约由 Worker 回收器 fencing、停止宿主并回收 Workspace；队列中已有 Run 按 FIFO 重新尝试。
- 不自动重放已进入 Runtime 或状态为 UNKNOWN 的 Run。

## Capabilities

### New Capabilities

- `prestart-run-resource-recovery`: 预启动 Run 失败或排队时安全收敛 Sandbox 和 Workspace 租约，防止资源锁永久阻塞队列。

### Modified Capabilities

无。

## Impact

影响 `ControlPlaneService.prepare_claimed_sandbox`、MySQL Sandbox/Workspace lease repository、Run Worker 预启动异常处理和回收流程；不改 API 或数据库结构。用户可见流程与错误状态映射见 `docs/原型/用户级沙箱并发槽位.html`；中文验收说明见 `docs/用户级沙箱并发槽位.md`。
