# 用户级沙箱并发执行槽位

## Why

当前 PER_USER 沙箱通过单个实例租约串行执行 Run。同一用户的多个对话即使复用策略相同，也必须等前一个 Run 完成，无法利用用户期望的并发能力。

## What Changes

- 明确一个用户独享一个 PER_USER SandboxInstance；同一实例在单次启动后承载多个受隔离的 Run 执行槽位。
- 每个 Run 使用独立 slot lease、fencing token、进程树、模型出站租约和取消目标；所有槽位必须在同一个 PER_USER Docker 容器内执行，不能为槽位新建 Docker 容器。
- 并发上限按已认证用户跨其全部活动 SandboxInstance 原子仲裁；有效上限为 1 时，任何第二个 Run 必须排队。
- 同一 Session 的后续 Run 即使使用新槽位或新 SandboxInstance，也能恢复固定 Harness Home；Runtime 为每个 Session 设置独立 HOME 目录。同一用户的 Run 共享容器 UID，因此 Session Home 目录不作为恶意代码边界。
- 在现有“我的任务”页允许用户设置个人并发偏好；排队时区分槽位已满和 Worker 未领取。
- 不能提供独立执行边界的 Provider 禁用并发槽位，安全退化为串行复用。
- 第二个及后续 Run 不为该用户另建 SandboxInstance，只在同一实例内申请独立 slot。
- “默认运行环境”继续只配置租户隔离策略，不放入用户并发偏好。

## Capabilities

### New Capabilities

- `concurrent-run-sandbox-slots`：在同一个用户专属 SandboxInstance 内并发运行互相隔离的 Run 槽位。

### Modified Capabilities

无。

## Impact

影响 SandboxProvider 协议、Worker 调度、沙箱租约持久化、RunSnapshot/执行上下文、个人并发偏好 API 和现有“我的任务”页面；不新增导航入口或修改默认运行环境页。V019 表结构已存在，本次只修正槽位计数事务和 Docker 执行载体，不新增 schema migration。原型见 `docs/原型/用户级沙箱并发槽位.html`。
