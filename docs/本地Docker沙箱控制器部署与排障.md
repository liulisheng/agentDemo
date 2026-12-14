# 本地 Docker 沙箱控制器部署与排障

## 用途与权限边界

本功能面向平台运维管理员，使用本地 Docker Engine 运行必须隔离的员工 Run。`sandbox-controller` 是唯一直接访问 Docker socket 的平台服务，只提供固定 Sandbox Provider 生命周期、Workspace 归档和 Runtime IPC。Backend、Run Worker 和 Approval Worker 不挂载 socket；沙箱容器不挂载宿主数据目录或 Docker socket。

```mermaid
flowchart LR
  API[Backend API] -->|内部 token| C[Sandbox Controller]
  W[Run Worker · egress lease] -->|内部 token + 有界 IPC| C
  C -->|唯一 socket 挂载| D[Docker Engine]
  D --> S[固定摘要沙箱容器<br/>无网络/宿主卷]
  S -->|模型请求帧| W
  W --> M[固定 ModelRoute]
```

```mermaid
sequenceDiagram
  participant O as 运维人员
  participant C as Compose
  participant W as Worker
  participant S as Sandbox Controller
  participant D as Docker Engine
  O->>C: 配置本地令牌与固定镜像摘要
  C->>S: 启动专用 Controller
  S->>D: 健康检查与摘要镜像检查
  W->>S: 认证后请求固定沙箱操作
  S->>D: 创建隔离容器并执行固定入口
  D-->>W: 有界 Runtime 结果/稳定失败
```

无新增业务数据表。Controller 的 opaque handle 绑定 platform、tenant、sandbox instance 和 Run；归档范围由 Worker 发来的 workspace scope 限定并逐项校验。Service token 与 handle signing key 只放在忽略的本机 `.env`，不得写入文档、日志、Run Trace、镜像层或 Git。

## 首次配置与启动

从项目根目录执行：

```bash
cd deploy/control-plane
cp .env.example .env
chmod 600 .env
```

将 `.env` 中的 MySQL 密码以及 `AGENT_PLATFORM_SANDBOX_CONTROLLER_TOKEN`、`AGENT_PLATFORM_SANDBOX_CONTROLLER_HANDLE_KEY` 替换为独立随机值，可分别用 `python -c 'import secrets; print(secrets.token_urlsafe(48))'` 生成。将 `AGENT_PLATFORM_SANDBOX_IMAGE` 设置为本机 Runtime 镜像的 `agent-platform/sandbox-runtime@sha256:<digest>`，不可使用浮动 tag。确认 Docker Desktop 正常并且 `docker info` 可返回 Engine 信息。首次变更服务前检查本地 Docker Desktop 上是否有其他栈的活跃任务；本指南不要求删除或重建 MySQL/objects 命名卷。

构建固定 Runtime 镜像后可读取其 digest：

```bash
docker image inspect agent-platform/sandbox-runtime:local --format '{{index .RepoDigests 0}}'
```

将真实结果粘贴到 `.env`，不要把结果替换成可变 tag。先保持 `AGENT_PLATFORM_DOCKER_SANDBOX_ATTESTED=0` 和 `AGENT_PLATFORM_DOCKER_SANDBOX_RUNTIME_EXECUTION_ATTESTED=0`，直到后文验证全部通过。然后检查并构建服务：

```bash
docker compose --env-file .env -f docker-compose.yml config --quiet
docker compose --env-file .env -f docker-compose.yml build sandbox-controller backend worker
docker compose --env-file .env -f docker-compose.yml up -d sandbox-controller backend worker web
```

Controller 只接入 Compose 内部 `sandbox-control` 网络，不发布宿主端口。查看健康与服务日志：

```bash
docker compose --env-file .env -f docker-compose.yml ps sandbox-controller backend worker
docker compose --env-file .env -f docker-compose.yml logs --tail=100 sandbox-controller backend worker
```

## 验收和可用条件

在开放 Runtime execution attestation 前，需验证：

1. Compose 展开配置中 Docker socket 只在 `sandbox-controller` mounts 下；API/Worker/Runtime 无 socket、Docker CLI 或宿主路径 bind mount。
2. 没有令牌的 Controller HTTP/WebSocket 请求返回 401；固定接口拒绝任意命令、镜像、挂载、未知 handle 和越界 Workspace。
3. Provider health/options 对 Docker Engine、固定镜像摘要和 Runtime execution 状态一致报告；Controller 关闭或认证失败时是 unavailable。
4. 本机 runc Run 经 Worker → Controller → Sandbox Runtime 完成；多 Workspace 仅包含授权 Conversation，输出仅回收到已授权目录。
5. 模型 egress mock 只在 Worker 收到测试凭据；Controller、Runtime 配置和日志不含凭据。
6. 取消与超时关闭 Runtime WebSocket 和 docker exec，销毁实例并释放 Workspace/egress lease；Controller 故障时无宿主机降级执行。

完成后才在本地 `.env` 将上述两个 Docker attestation 显式置为 `1` 并重建 backend/worker。示例环境仍默认为 `0`。API 的 `/api/v1/sandbox-providers` 应对 `runc` 返回 `available` 和 `runtime_execution=true`；其他 runtime/provider 不能因此被视为已验收。验证明细和命令应追加在[验证记录](验证记录.md)。

## unavailable 排障

| 表现 | 检查 | 处理 |
|---|---|---|
| `SANDBOX_PROVIDER_UNAVAILABLE` / Controller unreachable | `docker info`、Controller health、内部网络 | 先恢复 Docker Engine，再查看 Controller 日志和 health；不要在 Worker 上执行相同 Run |
| `SANDBOX_CONTROLLER_UNCONFIGURED` | 本机 `.env` 对应两个内部随机值是否存在且足够长度 | 使用本机密钥管理工具生成并重启 API/Worker/Controller；不要复制示例占位值 |
| `SANDBOX_CONTROLLER_AUTH_FAILED` | API、Worker、Controller 是否使用同一个本机 token | 对齐本机配置并重建相关服务；不要公开记录 token |
| 固定 Runtime 镜像未预载 | `.env` digest 与 Docker 本地镜像 RepoDigest | 构建、读取 digest、更新 `.env`，重新检查 capability |
| `SANDBOX_RUNTIME_EXECUTION_UNKNOWN` | Controller/Worker 连接中断或超时记录 | 按不确定结果处理，确认容器已回收；不可自动重放有副作用 Run |
| Web 前端可访问但 API 无响应 | Backend health 与 Docker 容器状态 | 检查 Backend 日志和 Engine；重启 Backend 时不删除持久卷 |

## 回滚

停止领取新 Run 后，先检查并回收 Controller 管理的临时 Sandbox，再将本机两个 Docker attestation 设为 `0`，重启 Backend/Worker。需要停止 Controller 时使用 Compose `stop sandbox-controller`；需要撤回整项服务时修改 Compose 后执行常规 `up -d`。不得执行 `down -v` 作为沙箱排障步骤；该命令会删除本地 MySQL 和对象工作区卷。

## 原型与验证

独立静态运维原型为[本地 Docker 沙箱控制器](原型/本地Docker沙箱控制器.html)，使用演示数据，按钮不连接 Docker 或真实配置。验证命令：

```bash
cd backend && PYTHONPATH=src python -m pytest tests/test_sandbox_controller_protocol.py tests/test_sandbox_controller_server.py tests/test_remote_docker_sandbox_provider.py tests/test_control_plane_workspaces.py tests/test_sandbox_runtime_protocol.py -q
cd deploy/control-plane && docker compose --env-file ../../deploy/control-plane/.env.example -f docker-compose.yml config --quiet
```

已验证：Controller 协议/服务端、Remote Provider 和 Workspace/Runtime 协议测试通过。尚需在 Docker Engine 恢复后验证：服务构建和挂载检查、本机 Compose Controller health、真实 runc Runtime Run、模型 egress mock、取消回收及 unavailable fail-closed。原型不连接服务；本机 Docker daemon 当前不可响应时，不能宣称 Provider 已可用。
