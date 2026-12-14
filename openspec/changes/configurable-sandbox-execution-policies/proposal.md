# Proposal

## Why

当前 Worker 在宿主机执行 Runtime，工作区隔离不等于执行隔离；同时所有 Run 统一启动沙箱会造成不必要的资源开销。需要为可信只读任务、不同沙箱复用范围和多个沙箱后端提供明确的管理员策略，避免任务权限越界或沙箱不可用时回退宿主执行。

## What Changes

- 在租户默认运行环境页增加租户隔离默认策略，并在员工 Deployment 运行配置中支持继承或显式覆盖。
- 支持受信 Worker 执行（不启动沙箱）和必须沙箱执行两种策略；无沙箱执行仅限审核过的固定工具/API。
- 沙箱执行支持按用户、按 Conversation 复用和每 Run 新建；提供并发上限与空闲回收配置，并解释不同 Conversation 复用时的状态共享边界。
- 展示 Docker 当前可用状态，以及 Kubernetes、gVisor、CubeSandbox 的未部署/未验证状态；策略只能选择满足要求且可用的后端。
- Run 固定策略快照；要求沙箱的任务在后端不可用时排队或失败，禁止降级到 Worker 宿主机。
- 实现策略 API、Run 策略快照、租约/配额调度、Docker Runtime 执行、管理 UI 与安全审计；gVisor、Kubernetes 和 CubeSandbox 按独立 Provider 能力接入并经目标环境验证后启用。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `workspaces-and-sandboxes`：补充执行模式、复用范围、任务能力白名单、多后端策略和资源队列行为。

## Impact

- 管理 UI：扩展现有“默认运行环境”页和员工 Deployment 运行配置弹窗，沿用当前作用域选择、租户上下文和表单样式。
- 后端配置/API：版本化策略保存、租户默认解析、RunSnapshot 固定、Provider capability/availability API。
- Worker/调度：按用户/Conversation/Run 复用范围排队与领取；具备租约、fencing、资源配额、超时、取消和孤儿回收。
- 沙箱后端：Docker 当前优先；gVisor/Kubernetes/CubeSandbox 只有完成部署与安全验收后才能标为 available。
- 原型：`docs/原型/沙箱执行策略配置.html`、`docs/原型/运行策略独立面板.html`。
