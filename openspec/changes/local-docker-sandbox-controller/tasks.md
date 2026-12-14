# Tasks

## 1. 受限 Controller 协议

- [x] 1.1 定义严格 Controller RPC 请求/响应 schema、部署级 token 验证和不可伪造的 sandbox handle；拒绝额外字段、任意 command/image/mount 和跨租户/未知 handle。验证：`backend/tests/test_sandbox_controller_protocol.py` 覆盖 auth、handle fencing、请求大小和拒绝原始错误。
- [x] 1.2 实现 Controller health/capability、固定 Docker lifecycle 和受限 Workspace archive endpoints；用现有 Docker Provider 复用固定 runc 容器参数，但 Controller 需校验 workspace tar 条目后才传给 Docker。验证：`backend/tests/test_sandbox_controller_protocol.py`、`backend/tests/test_sandbox_controller_server.py` 与 Docker Provider contract tests 覆盖固定参数、授权归档、链接/配额拒绝和幂等销毁。

## 2. Worker Remote Provider 与 Runtime IPC

- [x] 2.1 实现 `RemoteDockerSandboxProvider`，通过内部认证协议调用 Controller；API/Worker 共用一致 availability，Controller unhealthy/auth fail/runtime attestation off 时返回 unavailable。`backend/tests/test_remote_docker_sandbox_provider.py` 覆盖认证、availability、lifecycle 和禁止任意 command/image/provider 参数。
- [x] 2.2 实现有界 WebSocket Runtime frame relay；Worker 保留 ModelRoute egress lease，Controller 只转发固定 I/E/R/Z/X frame，执行镜像内固定入口。验证：unit 测试覆盖 frame 边界、egress mock 转发和 cancel/断线杀掉 runtime exec；真实 Docker egress/Secret 配置检查仍由 3.4 验收。
- [x] 2.3 通过 Remote Provider 验证 Workspace 多目录 sync-in/out、PER_USER fencing、输出回收和 manifest 更新。验证：运行 `tests/test_control_plane_workspaces.py`、`tests/test_sandbox_runtime_protocol.py`、Remote Workspace transfer 测试及本机 Docker Controller Runtime smoke。

## 3. Compose 发布与运维验收

- [x] 3.1 新增专用 Controller Dockerfile/命令和本地 Compose 服务；只给 Controller 挂 Docker socket，不发布 Controller 宿主端口，不给 API/Worker/Sandbox Runtime socket、CLI 或宿主数据卷。验证：`docker compose config --quiet`、`docker inspect` mounts 和容器命令检查。
- [x] 3.2 内部 token 只通过忽略的本地 `.env` 传递，更新 `.env.example` 生成说明；本地 Compose 经 runc/IPC 验收后显式启用本地 Docker runtime attestation，其他部署默认关闭。验证：diff 未包含本机令牌、`.env` 权限为 0600、未认证请求 401、runc/Runtime E2E 成功后本地 attestation 为 1。
- [x] 3.3 新增独立静态原型 `docs/原型/本地Docker沙箱控制器.html`，更新中文 Docker 运维/数据与 API 文档，说明 socket 边界、状态、错误、启动、回滚和 unavailable 安全行为。验证：HTML parser、内联脚本 `node --check`、窄屏/键盘静态交互检查及 `git diff --check`。
- [x] 3.4 本机 Docker 构建并发布 API/Worker/Controller/Sandbox Runtime；真实 Runtime RunRequest 经 Controller 在容器内执行并回收获准 Workspace，未授权 Workspace ID 被拒绝，模型 Secret 只到 Worker egress，取消与 Controller 故障不回退。验证 `/api/health`、runc Provider available、Worker heartbeat、Runtime success/cancel/unavailable、容器安全参数与日志脱敏；删除临时容器，不删除 MySQL/objects 命名卷。API Sessions smoke 另返回 `ENGINE_CONFIGURATION_REQUIRED`，已记录为模型运行配置问题，不伪报为沙箱成功。
