# Proposal

## Why

本地 Compose 已有独立 Sandbox Runtime 镜像和真实 runc 集成测试，但运行中的 Docker Provider 无法创建容器：API/Worker 镜像没有 Docker CLI，也不挂载宿主 socket，因此 Provider 正确返回 unavailable。需要提供本地受限 Sandbox Controller，使重要 Run 能在 Docker 隔离容器中执行，同时不把 Docker socket 的宿主控制权限交给通用 Worker。

## What Changes

- 增加本地 Docker Sandbox Controller 服务，作为唯一持有 Docker socket 的服务；仅提供固定镜像创建、状态检查、工作区传输、固定 Runtime 入口执行、停止和销毁操作。
- API/Worker 通过 Compose 私有网络和短期/部署级内部认证连接 Controller；不得挂载 Docker socket、不得提交任意命令、镜像、宿主路径或 Provider 参数。
- Runtime 模型 egress 仍由 Worker 内存 lease 注入固定 ModelRoute 凭据；Controller 和沙箱容器不持有上游模型 Secret。
- 本地 Compose 在镜像、Controller 权限、容器安全参数、网络隔离、租约/取消/回收和 Runtime egress 验收通过后启用 Docker runc；Controller 不健康或认证失败时保持 unavailable 并 fail closed。
- 增加部署/排障文档和独立 Controller 运维原型；其他 Docker/Kubernetes/CubeSandbox 部署继续要求各自独立 attestation。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `workspaces-and-sandboxes`：补充受限 Docker Controller 的宿主权限边界、运行可用条件及不可用时的 fail-closed 行为。

## Impact

- Backend：Docker Sandbox Provider 的远程 Controller client、Controller 服务端、内部认证、双向 Runtime frame/模型 egress 流、workspace archive 传输。
- Compose：新增私有 Sandbox Controller 服务；仅该服务挂载 Docker socket，API/Worker 不挂载；本地配置可在验收后选择该 Provider。
- Tests：Controller RPC allowlist/auth、容器参数、跨 Conversation Workspace、模型 egress lease、超时/取消/销毁和 Compose 可用性集成验证。
- Docs/原型：更新 Docker 本地部署边界、启动/排障、attestation 和回滚说明，提供独立运维 HTML 原型。
- 不新增业务 MySQL schema；不把 Docker socket 直挂 API/Worker；不提供 Controller 任意 Docker API 或通用命令执行端点。
