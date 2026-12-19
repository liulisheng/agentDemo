# Docker 本地验证指南

本 Compose 栈供本地验收数字员工管理台、资源中心和员工运行配置使用，包含 MySQL 8.4.10、FastAPI 控制面、EngineProvider、独立 Run Worker、Nginx 前端和 LocalObjectStore。默认 `AGENT_PLATFORM_RUNTIME_ENGINE=deepseek`，使用 Fake Identity，不接入真实租户身份；对象文件和 MySQL 数据持久化在 Docker 命名卷中。将该变量显式设为 `fake` 并重启 backend/worker 可切回离线模拟。

## 架构与启动流程

```mermaid
flowchart LR
    Browser[浏览器 localhost:8088] --> Web[Nginx 静态管理台/API 代理]
    Web -->|/api/*| API[FastAPI 控制面]
    API --> Registry[DeepSeek Harness Provider]
    API --> DB[(MySQL 8.4.10)]
    DB --> Worker[独立 Run Worker]
    Worker --> Harness[DeepSeek Harness SDK]
    Harness --> Model[租户 ModelRoute / 本地 Mock]
    API --> Store[(LocalObjectStore)]
    DB --- DBVolume[(control-plane-mysql volume)]
    Store --- ObjectVolume[(control-plane-objects volume)]
```

```mermaid
sequenceDiagram
    participant Compose as Docker Compose
    participant DB as MySQL
    participant Bootstrap as Migration/Seed 容器
    participant API as FastAPI
    participant Web as Nginx
    Compose->>DB: 启动并等待健康检查
    Compose->>Bootstrap: 运行显式 migration apply
    Bootstrap->>DB: 应用所有尚未应用的 V001–V017
    Bootstrap->>DB: 幂等写入 Fake 身份、租户和用户
    Compose->>API: 启动并执行只读 schema preflight
    API->>DB: 创建 MySQL 仓储连接池
    API->>API: 注册 DeepSeek Harness Provider 和 LocalObjectStore
    Compose->>Worker: 注入同一 EngineProvider 配置
    Worker->>Harness: 按固定 RunSnapshot 调用 Harness
    Compose->>Web: 启动静态页面与 /api 反向代理
    Browser->>Web: 管理台路由
    Web->>API: 带 X-Fake-User 的 /api/v1 请求
```

## 数据与 API 状态

| 数据 | 所在位置 | 生命周期 |
|---|---|---|
| 租户、员工、Skill/Tool 版本、Hub/Grant、Deployment、Session、Run、Trace | `control_plane_mysql` 命名卷中的 MySQL | `docker compose down` 保留；`down -v` 删除 |
| ZIP 文件、Skill 辅助文件和其它 MediaAsset 内容 | `control_plane_objects` 命名卷中的 LocalObjectStore | `docker compose down` 保留；`down -v` 删除 |
| ZIP staging | 后端进程内存 | 后端重启或过期后需重新 Preview |

健康探针 `/api/health` 无需身份。管理 API 从 Nginx 同源转发到 FastAPI；`/api/v1/*` 通过 `X-Fake-User` 选择 `admin-local`、`member-local` 或 `admin-other`。页面默认管理员身份，可以在管理壳顶部切换租户和成员角色。MySQL 启动后，`bootstrap` 容器显式应用所有未应用 migration（当前至 V017）并幂等写入 Fake 身份；后端不会在每次启动时自动执行 DDL。

本地员工运行配置入口位于 `/enterprise/workbench` 当前员工旁的“运行配置”；个人/租户全局默认入口位于 `/enterprise/runtime-environment`。EngineProfile 与 ModelRoute 分开选择和保存，改变引擎不会替换模型；Deployment 新修订只影响之后创建的 Session。默认 MySQL/Compose Provider 清单只包含原生 `deepseek_harness`；显式切回 Fake 后只显示模拟 `fake`。ModelRoute 必须指向当前租户可访问的兼容 Endpoint，Worker 才能执行模型请求；Claude Code 尚未注册。

## 启动

首次启动时复制环境模板并生成本地随机密码。不要将 `.env` 密码提交到代码库：

```bash
cp deploy/control-plane/.env.example deploy/control-plane/.env
```

将 `.env` 中两个 `replace-with-...` 替换为随机密码，然后构建并启动：

```bash
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml up --build -d
```

Compose 会等待 MySQL 健康检查，再显式执行所有未应用的 migration（当前至 V017）和 Fake 租户身份 seed，然后启动后端、Run Worker 和前端。backend 与 Worker 使用相同的 `AGENT_PLATFORM_RUNTIME_ENGINE`；DeepSeek profile/provider/model 参数也同步传入，两端不一致时不要开放新 Profile。租户模型 SecretRef 仅映射到 Worker 环境，API 和 Web 容器不接收模型密钥。API 仍以 Fake Identity header 校验当前身份；管理台顶部可切换租户 A 管理员、租户 A 成员和租户 B 管理员。

MySQL 仅绑定到本机 `127.0.0.1:3309`，可用于本机检查 schema 或运行 MySQL 集成测试；应用流量仍通过 Web 容器代理到后端。

Fake seed 只创建身份、租户和角色，不创建员工/Skill/Tool 演示数据，因此全新卷的列表为空。当前运行实例已添加一组可操作的验收数据：租户 A 的“Docker 验收样例”员工及 DRAFT v1、一个已发布 Skill 和一个已发布 Tool；已通过 API 创建/列表/详情/PATCH 验证。请使用“租户 A · 管理员”身份查看和编辑。租户 A 成员为只读，租户 B 与租户 A 数据隔离。

打开管理台：<http://localhost:8088/enterprise/employees>。可先在“数字员工”页面创建员工，再进入详情配置版本；“资源中心”提供租户资源发布、Grant、COPY/REFERENCE；“部署记录”查看部署与审计。健康检查端点为 <http://localhost:8088/api/health>，OpenAPI 为 <http://localhost:8088/docs>。

旧 `/workspace/gallery`、`/enterprise/platform` 地址由 Nginx 直接重定向到 `/enterprise/resources`；根路径 `/` 重定向到 `/enterprise/employees`。若浏览器仍停留在旧页，刷新该标签即可触发重定向。

已验证 Docker Compose 启动 `mysql`、`bootstrap`、`backend`、`worker`、`approval-worker`、`web` 服务；MySQL health check、migration 和身份 seed、后端 health check、Nginx 管理台路由、DeepSeek Provider 清单及带 Fake 身份的 MySQL 读取均成功。DeepSeek Harness 通过本机确定性 ModelRoute 完成的 Run/Trace 验收记录见[验证记录](验证记录.md)。当前浏览器 URL 只绑定 `127.0.0.1`。V009 本地验收已执行备份、preflight、apply 和 postflight；详情见[验证记录](验证记录.md)。

## 沙箱 Provider 当前状态

Docker 本机受限容器 lifecycle smoke 与本机 runc RunRequest→SandboxRuntimeExecutor→Provider→Harness Runtime 集成测试通过：固定 digest 镜像、非 root、只读根文件系统、capabilities 全部丢弃、no-new-privileges、无网络、CPU/内存/PID 限制；运行期间生成的文件只回收到当前授权 Workspace，其他 Conversation 文件不可见。模型请求通过 Provider IPC 回到 Worker 的固定 ModelRoute egress lease，实际测试密钥只送到 Worker 侧假模型端点。当前 Compose Worker/API 镜像没有 Docker CLI 或宿主 Docker socket，Runtime attestation 默认关闭，故服务端 Provider 状态仍为 unavailable。不得只设置 `AGENT_PLATFORM_DOCKER_SANDBOX_ATTESTED=1` 来启用 Run；需要隔离 Controller/Provider 执行权限、外部 MCP Profile 沙箱映射、Workspace/Secret/取消/回收验收通过后，再单独设置 Runtime execution attestation。

已增加独立 `Dockerfile.sandbox` 和 `sandbox-runtime/package-lock.json`，用固定 Node 镜像与 DeepSeek CLI 0.2.2-rc.5 构建独立 Runtime 镜像；该 CLI 不进入控制面/Worker 镜像。镜像在 Docker runc 下完成本机 Mock Harness 调用实测，容器使用 UID/GID 65532、只读根文件系统、无网络和 drop ALL capabilities；容器总 CPU/内存/PID 上限覆盖同一用户的并发槽位。`/tmp` 保持 noexec；每个 Run 使用独立 native cache 临时目录，以便 Node 扩展完成 dlopen。Docker Provider 将每用户持久 Home 卷挂载到 `/runtime-home`，每个 Session 使用独立 HOME 子目录。

用户级并发槽位在同一个 PER_USER Docker 容器内通过 `docker exec` 启动逐 Run Runtime 进程组，不为每个槽位创建容器。每个 Run 有独立的 PID 文件、active 围栏、Session HOME 路径、临时目录、Workspace fencing 授权和模型出站租约；CPU/内存/PID 由宿主容器总预算约束，不能将单个 Run 进程组当作独立 cgroup。取消会先撤销 active 标记，再终止对应进程组；不能确认清理时保留该用户并发额度。MySQL claim 锁定个人偏好行并跨该用户活动 SandboxInstance 汇总槽位，因此有效上限为 1 时第二个 Run 在 Provider 启动槽位前排队。远端 Controller 使用签名槽位引用，引用绑定同一宿主容器、Run 和 fencing token。MySQL、ControlPlane 和 Docker opt-in 测试已覆盖用户总额度、排队、同容器双槽、单槽取消和 Session Home 恢复；真实生产部署逐级 rollout、runsc 和长时间并发负载尚未验收。

本地构建和检查镜像：

```bash
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml build backend
docker build -f deploy/control-plane/Dockerfile.sandbox \
  --build-arg CONTROL_PLANE_IMAGE=agent-platform/control-plane-api:local \
  -t agent-platform/sandbox-runtime:local .
docker run --rm --entrypoint /opt/dsh/node_modules/.bin/dsh \
  agent-platform/sandbox-runtime:local --version
AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 \
AGENT_PLATFORM_SANDBOX_TEST_IMAGE=agent-platform/sandbox-runtime@sha256:<本地镜像摘要> \
PYTHONPATH=backend/src:harness-engine/src \
  python -m pytest backend/tests/integration/test_docker_sandbox_provider.py -q
```

此镜像现已通过 `SandboxRuntimeExecutor` 固定入口运行 DeepSeek Harness Runtime；本地 runc 集成把模型 API 调用经 Provider IPC 代理到 Worker 侧假模型服务，容器不需要外网。`AGENT_PLATFORM_DOCKER_SANDBOX_RUNTIME_EXECUTION_ATTESTED` 和 `AGENT_PLATFORM_KUBERNETES_RUNTIME_EXECUTION_ATTESTED` 默认关闭。Compose Worker 继续不挂载 Docker socket；生产 Controller/Provider 的 egress route、外部 MCP Profile 的 sandbox command/cwd 映射和跨 Conversation Workspace 授权尚待目标环境验收，当前部署仍不启用该能力。

只读检查当前 Provider 状态：

```bash
curl -fsS -H 'X-Fake-User: admin-local' http://127.0.0.1:8088/api/v1/sandbox-providers
docker info --format '{{json .Runtimes}}'
```

Docker Desktop Engine 的 RuntimeClass 中 runc 可用于本机 hardened container smoke，Docker Engine 本身仍未注册 runsc。已在临时 kind v1.35.8/arm64、Linux 6.10.14、containerd 2.3.4 环境验证 runsc Pod、文件同步、Pod 安全配置和 NetworkPolicy 入/出站默认拒绝；containerd 1.7.24 与新版 gVisor shim v3 不兼容。后端镜像现带 SHA-256 固定的 kubectl v1.35.8；接入不同 Kubernetes 小版本时需在构建时将 `KUBECTL_VERSION` 和对应官方校验值一并调整。Kubernetes Pod Provider 默认不注册；需在隔离集群为 Worker 提供只读 kubeconfig/短期 ServiceAccount Token、沙箱 namespace 的最小 RBAC，并完成 CNI NetworkPolicy 和 RuntimeClass 验收后再设置 `AGENT_PLATFORM_KUBERNETES_PROVIDER_ENABLED=1`。`*_ATTESTED` 标志只是运维验收输入，不能使尚未迁入的 Run Runtime 变为可执行；Registry 仍因 `runtime_execution=false` 阻止领取。CubeSandbox 已完成接口/部署边界评估，但本机无 KVM 目标节点，Provider 保持 unavailable。无沙箱 Worker 模式仅可执行平台审核的固定只读能力；包含工作区、MCP、任意代码/命令或未审核工具的 Run 必须等待已验收沙箱，不得在 Worker 宿主机执行。策略、Provider 状态、隔离边界和回收流程见[沙箱执行隔离策略数据与 API 说明](沙箱执行隔离策略数据与API说明.md)。

当前 Worker 已实现按 RunSnapshot 路由可信 Worker 白名单与沙箱所需任务，并按用户/Conversation/Run scope 进行租约串行、配额排队、fencing、TTL 回收和状态审计。Harness Runtime 可经 `SandboxRuntimeExecutor` 使用固定 Provider 入口在容器内执行；生产 Provider 默认仍因 Runtime execution attestation 关闭而返回 `unavailable`。排查状态时先读取 API 返回的 `reason`，再检查 `SANDBOX_PROVIDER_UNAVAILABLE`、`SANDBOX_SCOPE_OR_QUOTA_BUSY` 稳定错误码和对应审计事件；不要把 Docker socket 挂给 Run 容器，也不要手工修改数据库将 Provider 标为 available。

员工工作台对 FAILED Run 显示脱敏的原因和下一步。`SANDBOX_PROVIDER_UNAVAILABLE` 表示任务尚未进入 Runtime、也未回退到 Worker 宿主机；用户应联系管理员验收/启用 Provider 后再提交。Trace 为空时失败摘要仍显示，运行日志入口会说明该 Run 没有额外日志；未知错误类别显示通用排查提示。UI 不展示原始异常、Secret、Prompt 或宿主绝对路径，不自动重试失败 Run。Run API 的 `error_category` 和脱敏 Trace 是诊断依据；当前 API/Web health 正常且 Run `error_category=SANDBOX_PROVIDER_UNAVAILABLE` 时，先按 Provider unavailable 检查，不要误判为模型或 Worker 宕机。

Run 失败提示使用固定类别映射：`SANDBOX_PROVIDER_UNAVAILABLE` 告知任务尚未执行并联系管理员完成后端验收；`SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED` 引导管理员检查后端能力和员工策略；`ENGINE_CONFIGURATION_REQUIRED` 引导管理员检查 Engine、ModelRoute 和凭据配置；`SANDBOX_RUNTIME_EXECUTION_FAILED` 提醒展开脱敏运行日志，确认操作安全后再手动重提。未知类别不回显服务端错误字符串。`UNKNOWN` 通常表示结果待确认，不显示立即重试建议；`RUN_LEASE_EXPIRED_RESULT_UNKNOWN` 且 `started_at` 为空时显示任务未启动，不要求远端对账。错误原因只显示给当前 Conversation 的授权参与者；用户不能读取其他租户 Run 的类别或 Trace。

查看容器与日志：

```bash
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml ps
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml logs -f backend web
```


## 本地 Docker 沙箱 Controller

沙箱 Provider 在 Compose 中由 `sandbox-controller` 代理 Docker Engine。只有该服务挂载 Docker socket；Backend 和 Run Worker 通过 `sandbox-control` 内部网络和部署令牌调用固定协议，不持有 socket 或 Docker CLI。Controller 不发布宿主端口，Sandbox Runtime 容器只接收固定 digest 镜像、固定 Runtime 入口和当前 Run 授权的 Conversation Workspace。模型 Secret 仍只由 Worker 的 egress lease 持有。

Controller 健康或认证失败、固定镜像不可用、Runtime attestation 未完成时，Provider 应显示 unavailable；需要沙箱的任务不会在 Worker 宿主机回退执行。运维状态原型见[本地 Docker 沙箱控制器](原型/本地Docker沙箱控制器.html)，部署、令牌、验证及排障步骤见[本地 Docker 沙箱控制器部署与排障](本地Docker沙箱控制器部署与排障.md)。

## 停止和重置

停止容器但保留员工、迁移和对象数据：

```bash
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml down
```

彻底重置本地验收数据时，使用 `down -v` 删除 Compose 命名卷；该操作会删除此 Docker 验收栈的全部 MySQL 和对象文件数据：

```bash
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml down -v
```

## 范围

- Fake Runtime 会返回可重复的模拟结果，不调用真实模型或工具执行器。
- Fake Identity 仅用于本机验收，不能公开暴露到网络。
- 对象存储使用 LocalObjectStore；MinIO、S3、OSS、COS 和生产密钥管理仍需单独配置与验证。
- ZIP Preview staging 是后端进程内存状态；若容器重启或预览过期，重新预览 ZIP 后提交。
- 前端生产打包当前有约 1.31 MB 主 JS chunk 的体积提示，但不影响本地验证功能。
- 本地页面仍使用 Fake Identity，不代表真实租户身份；默认 DeepSeek Harness Run 使用租户配置的本地确定性 ModelRoute，证明 SDK/Worker/Run 链路，不代表 DeepSeek 云端模型推理。云对象存储、生产 Secret Manager、TLS、生产网络策略和多实例 staging 协调仍未验证。

## MySQL 启动时的连接恢复

Docker 自动重启已有容器时不会重新执行 Compose 的依赖健康等待；MySQL 还未监听时，API 或 Worker 的连接池可能收到 `2002` / `2003`。连接池启动时最多尝试 12 次，相邻尝试间隔 1 秒；其他错误立即失败，重试耗尽后仍抛出最后一次错误并交给现有重启策略处理。等待时间不包括每次建连本身的耗时，不重试业务事务。日志不输出密码或连接凭据。

```bash
docker compose --env-file deploy/control-plane/.env -f deploy/control-plane/docker-compose.yml ps
docker compose --env-file deploy/control-plane/.env -f deploy/control-plane/docker-compose.yml logs --timestamps --tail=100 mysql approval-worker
```

2026-12-11 本地发布验证：定向回归测试 10 项通过。完整镜像构建在下载 Harness runtime 依赖时长时间无进展后停止；随后使用 `deploy/control-plane/Dockerfile.mysql-retry` 从现有 `agent-platform/control-plane-api:local` 镜像构建过渡镜像，只替换连接池模块。通过 `deploy/control-plane/docker-compose.mysql-retry-override.yml` 将 Backend、3 个 Run Worker 和 Approval Worker 更新到 `agent-platform/control-plane-api:retry-0aa2488-20261203`，五个容器镜像 ID 相同。Backend `/api/health` 返回 200，Worker 容器内 MySQL `SELECT 1` 返回 1；在 Worker 容器中对实际部署模块注入两次 2003 后恢复，验证第三次连接成功且等待为 `[1, 1]` 秒。MySQL、Web 和数据卷未重建。随后重启 Docker Desktop 完成真实冷启动验证：MySQL healthy，Backend/Web health check 通过，3 个 Run Worker 与 Approval Worker 均运行；Backend、3 个 Run Worker 和 Approval Worker 在 MySQL 启动早期各遇到一次 2003，连接池按有限重试后成功启动，相关容器 RestartCount 为 0；重启后 MySQL `SELECT 1` 返回 1，`/api/health` 返回 `{"status":"ok"}`。Run Worker 在 Docker 停机时记录过一次心跳连接错误，冷启动后未再次出现。`docs/原型/MySQL启动连接恢复.html` 只是静态运维状态示意，不连接服务，也不代表新增实际页面。

本地过渡覆盖层仅适用于已存在 `agent-platform/control-plane-api:retry-0aa2488-20261203` 镜像的环境，不替代将源码修复合入实际部署版本。重新执行 Compose 时必须同时传入原部署的 Compose 文件和该覆盖层，否则可能恢复旧镜像；带覆盖层操作时以容器标签记录的原部署文件及环境文件为准。覆盖层为 Run Worker 和 Approval Worker 设置 10 分钟停止宽限期；Backend 使用默认停止宽限期。发布或回滚 Worker 前仍应停止新任务提交并确认正在执行的任务能安全结束。正常发布应以目标版本源码包含连接池修复为前提重新构建；回滚时确认任务已排空，使用原部署 Compose 文件且不传覆盖层重建 Backend、Run Worker 和 Approval Worker。不得用 `down -v` 排查此问题。

Backend 容器重建后，若容器 IP 改变，当前 Nginx 配置可能继续连接启动时解析的旧地址并返回 502。本次日志显示旧上游 `192.168.0.2:8000` 连接拒绝，Docker DNS 已解析到新 Backend `192.168.0.3:8000`；重启 `web` 容器后恢复。仅重建 Backend 后如出现同类日志，可用 `docker compose -f deploy/control-plane/docker-compose.yml -f deploy/control-plane/docker-compose.mysql-retry-override.yml restart web` 让 Nginx 重新解析服务地址，再从浏览器复测 API。
