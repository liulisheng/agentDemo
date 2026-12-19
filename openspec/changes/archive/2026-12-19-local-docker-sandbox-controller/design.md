# Design

## Context

参见 `proposal.md` 和 `specs/workspaces-and-sandboxes/spec.md`。现有 `DockerSandboxProvider` 直接调用本地 `docker` 命令，Runtime 通过 `docker exec -i` 启动固定入口；Compose API/Worker 镜像既无 Docker CLI 也无宿主 socket，因此运行中 Docker Provider 必须保持 unavailable。Docker runc 镜像、Runtime IPC、模型 egress lease 和 Workspace 进出同步已在隔离测试中验证。

本期目标仅是本机 Docker Compose：引入一个独立、受限的 Docker Sandbox Controller。Controller 不执行用户脚本本身；它只创建并操作已固定 image digest、容器参数和固定 Runtime entrypoint 的沙箱。

## Goals / Non-Goals

**Goals:**

- Compose 中的重要 Run 能通过 Worker → Controller → Docker Engine → Sandbox Runtime 真正在隔离容器中执行。
- 只有 Sandbox Controller 持有 `/var/run/docker.sock`；API、Run Worker、Approval Worker 和 Sandbox Runtime 均不持有。
- Controller 只接受固定生命周期、Workspace archive 和 Runtime frame 协议；不接受任意 Docker API path、command、mount、image 或环境变量。
- ModelRoute Secret 继续留在 Worker 的 Run-scoped egress lease；Controller 只转发无 Secret frame。
- Controller 不健康、认证失败或执行结果未知时 fail closed；不切回 Worker Runtime。

**Non-Goals:**

- 不让普通 API/Worker 镜像获得 Docker CLI、socket 或宿主路径访问。
- 不启用 `runsc`、Kubernetes、CubeSandbox、外部网络或用户自选镜像。
- 不新增 MySQL 表或把沙箱运行中状态持久化到长期数据库。
- 不把本地 Compose 的固定服务令牌直接当作生产身份/授权方案；生产部署需独立使用受控 Controller、网络隔离和密钥轮换。

## Decisions

### Dedicated controller boundary

新增 `sandbox-controller` Compose service。它与 API/Worker 使用 Compose 私有网络；不发布宿主端口，仅挂载 Docker socket。服务以只读根文件系统、非特权容器、drop ALL capabilities、no-new-privileges 和资源限制运行；Docker socket 本身仍具宿主 root 等价权限，因此 Controller 只装载受限路由和现有 Docker Provider 操作，不加载 Run Worker、API 路由或员工 Runtime。

API 和 Worker 使用 `RemoteDockerSandboxProvider`。`/api/v1/sandbox-providers` 和 Worker 共用的 Provider Registry 均通过 Controller 的健康/能力接口读取状态。Compose 中仅当本地 Controller、镜像摘要、Runtime IPC 和归档用例测试通过时，显式启用本地 runc attestation；`runsc` 继续 unavailable。移除 Controller 或认证失败后，状态立即 unavailable。

### Controller wire contract

内部 HTTP API：

| Route | 用途 | 约束 |
|---|---|---|
| `GET /health` | Compose 健康检查 | 返回 service build/version、Docker Engine 可达状态；不返回 socket path 或环境变量 |
| `GET /v1/provider/options` | Provider availability | 返回 runc、runtime execution 与 Workspace transfer 能力；Controller/Engine 不健康时 unavailable |
| `POST /v1/sandboxes` | 创建固定沙箱 | Body 只含已验证 SandboxLaunchSpec 字段；固定 digest image、policy、resource/profile；拒绝额外字段 |
| `POST /v1/sandboxes/{ref}/start` | 启动容器 | `ref` 必须是 Controller 自己创建的 opaque handle |
| `GET /v1/sandboxes/{ref}` | 查询状态 | 只返回受限状态枚举 |
| `POST /v1/sandboxes/{ref}/stop` / `DELETE /v1/sandboxes/{ref}` | 停止/销毁 | 幂等；租户/平台归属由 Controller 保存的内存 handle registry 和 opaque label 校验 |
| `POST /v1/sandboxes/{ref}/workspace/in` | 同步工作区 | 接收只含授权 workspace_id 的有界 tar；Controller 仅执行固定 `tar -xf - -C /workspace` |
| `POST /v1/sandboxes/{ref}/workspace/out` | 回收工作区 | Controller 只执行固定目录 `tar -cf -`，限制归档响应大小；Worker 侧再校验路径/链接/配额 |
| `WS /v1/sandboxes/{ref}/runtime` | 固定 Runtime 执行与 egress relay | 二进制帧限额、固定 entrypoint、单连接总时限；只接受 I/R，输出只允许 E/Z/X |

所有 HTTP/WebSocket 请求要求部署级 Bearer token，采用 constant-time 比较；token 只由 `.env` 注入 API、Worker、Controller，禁止进入 Sandbox 容器、命令参数、日志和 Run Snapshot。Compose 私网内不发布 Controller 端口到宿主；控制面 access log 不记 token、帧正文或 archive bytes。

### Runtime 双向 IPC

Worker 仍创建 `SandboxModelEgressLease`，持有 ModelRoute Secret。Worker 连接 Controller WebSocket，发送固定 `I` init frame；Controller 启动沙箱的固定 Runtime 入口，并把容器 stdout frame 转发给 Worker。`E` frame 上行到 Worker 后，由 Worker 验证固定 Route、注入 Secret、返回 `R` frame；Controller 只将该响应 frame 写回沙箱 stdin。`Z` 返回 Run result；`X` 映射稳定失败类别。WebSocket 超时/关闭时 Controller 终止当前 `docker exec` 进程组，Worker 撤销 egress lease；不做宿主执行 fallback。

```mermaid
flowchart LR
  API[API · 无 Docker socket] -->|内部 token| C[Sandbox Controller]
  W[Run Worker · Run-scoped Secret] -->|内部 token + Runtime frame| C
  C -->|唯一 Docker socket 挂载| D[Docker Engine]
  D --> S[固定 digest Sandbox 容器<br/>无 socket、network none]
  S -->|E model frame| C
  C -->|frame stream| W
  W -->|固定 ModelRoute + Secret| M[模型 Endpoint]
  W -. 不挂载 .-> D
  API -. 不挂载 .-> D
```

```mermaid
sequenceDiagram
  participant W as Run Worker
  participant C as Sandbox Controller
  participant D as Docker Engine
  participant S as Sandbox Runtime
  participant M as 固定 ModelRoute
  W->>C: 创建 SandboxLaunchSpec（认证、digest pinned）
  C->>D: 固定 create/start 参数
  W->>C: workspace/in：逐 Conversation tar
  C->>D: 固定 tar stdin
  W->>C: WebSocket I frame：固定 Run envelope
  C->>D: docker exec 固定 runtime_entrypoint
  D->>S: 启动 Runtime
  S->>C: E frame：固定模型路径/请求体
  C->>W: 转发有界 E frame
  W->>M: 校验 Route 后注入 Secret
  M-->>W: 响应
  W-->>C: R frame
  C-->>S: 回写 frame
  S-->>C: Z/X 终态 frame
  C-->>W: 终态响应
  W->>C: stop/destroy 与 Workspace/out
```

### 数据、状态、授权和失败

- 无新业务数据表。Controller 内存 registry 只关联容器 opaque ref、固定 `platform_id/tenant_id/sandbox_instance_id/run_id`、创建时间和生命周期状态；不存 Conversation prompt、文件正文、Secret 或持久 Run 数据。Controller 重启后失联实例由 Docker managed labels/reclaimer 按已知 opaque instance 清理；不能确认状态时保持 UNKNOWN 并告警。
- Provider 状态：`UNAVAILABLE` → `AVAILABLE` 需认证成功、Docker Engine 可用、固定 image digest 可 inspect、runc/runtime capability 已验收；单 Run 生命周期为 `PROVISIONING → RUNNING → STOPPING → STOPPED/DESTROYED`，不确定结果为 `UNKNOWN`。
- Runtime 与 Workspace 权限由 Worker 的 RunSnapshot 和 Workspace leases 决定。Controller 逐请求绑定单个 handle；拒绝跨租户/平台 opaque ref、重复或越界 Workspace id、超限归档和过期操作。
- 取消/超时由 Worker 关闭 WebSocket；Controller 设置 deadline 并终止 `docker exec` 进程组；Worker 在终态撤销 egress lease 并释放全部 workspace/sandbox leases。destroy/stop 幂等。
- Controller 健康检查、认证或容器创建失败使用稳定 `SANDBOX_PROVIDER_UNAVAILABLE`；Runtime 传输结果未知标为 UNKNOWN、销毁疑似仍运行实例，不自动重放有副作用 Run，不改用 Worker Engine。

### 可观测性

Controller 日志只记录 sandbox opaque instance id、operation class、provider/runtime、HTTP 状态类别、耗时、文件数量和稳定错误类别。不得记录 token、Docker 参数原始数组、Model egress frame、archive 正文、host absolute paths 或完整异常 message。Worker Trace 继续保存策略版本、Controller/provider 状态、Sandbox opaque id、租约和稳定 error_category。

### 迁移、发布和回滚

无数据库 migration。1) 保留并检查当前本地 MySQL/objects 备份；2) 构建 API/Worker/Web、Controller 与 sandbox-runtime 镜像；3) Compose config 验证内部 token、Controller 私网和唯一 socket mount；4) 运行 Controller contract 与真实 Docker runc Runtime/Workspace/egress/取消测试；5) API/Worker 注册 Remote Provider，验证 health 和固定 runc capability；6) 才在本地 Compose 标记 Docker runc Runtime execution attested 并重建服务。回滚时先停止新 Run 领取、回收 Controller managed 容器，再撤销 Compose attestation 并回滚 API/Worker/Web/Controller 镜像；不清理 MySQL/objects 数据卷、不把 Run 移回宿主机。

## Risks / Trade-offs

- [Docker socket 仍使 Controller 具备宿主 root 等价能力] → socket 只挂载到专用最小 Controller；API/Worker/Runtime 无此 mount，RPC 仅暴露固定 schema 和固定命令。
- [Controller 令牌泄露可创建/控制受限 Sandbox] → 只经私网传递、恒时比对、禁止日志回显，并在 compose 关闭/轮换；Controller 仍将资源和参数限制在平台固定 allowlist。
- [WebSocket 断线导致 Runtime 结果不确定] → 有界 frame、Run deadline、杀进程组、fencing/lease 回收，记 UNKNOWN 并禁止自动重放。
- [宿主机 Docker Engine/runtime 与镜像摘要不匹配] → Controller 能力探测 fail closed，不把 runc smoke 误认为生产安全验收。

## Open Questions

无。生产 Controller 认证和跨主机传输仍属于后续部署方案，不属于本地 Compose change。

## 验证计划

- API/Worker 单测：Controller token 拒绝、opaque handle/tenant 约束、额外 JSON 字段拒绝、所有路由无 arbitrary command。
- Controller/Docker contract test：runc、digest pinned、network none、drop ALL、read-only root、无宿主 bind mounts、user 65532、resource limits 和幂等 destroy。
- Docker runc E2E：真实 Harness Run、PER_USER 第二 Workspace、未授权 Conversation 文件不可见、Worker 收到固定 ModelRoute egress response、Secret 不进入 Controller 日志/容器配置、cancel/timeout 清理。
- Compose 验收：API `/api/health` healthy，`/api/v1/sandbox-providers` 显示 runc available；关闭 Controller 后恢复 unavailable，Sandbox-required Run 失败且无 Worker fallback。
- 验证命令与结果写入 `docs/验证记录.md`；OpenSpec strict、Ruff、HTML parser、脚本语法、Frontend 测试/构建、Compose config 和 `git diff --check`。
