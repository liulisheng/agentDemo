# 沙箱执行隔离策略数据与 API 说明

状态：策略模型、租户默认 API、Deployment 覆盖 API、Worker 准入及沙箱租约代码已接入；本机 Docker runc 已通过真实 Worker HarnessRuntimeAdapter→SandboxRuntimeExecutor→Provider Runtime IPC 测试，验证 loopback 模型 egress lease、授权 Conversation Workspace 写入回收、取消撤权和沙箱无 Worker/Docker socket/其他 Conversation 数据。Runtime execution attestation 在所有 Provider 默认关闭；Kubernetes lifecycle/runsc 已在临时 kind 验证，完整 Worker Runtime IPC 仍待目标环境验收。更新日期：2026-12-14。

## 功能与使用角色

- 租户管理员可设置租户默认策略，并在员工 Deployment 上设置更严格或在租户默认允许范围内的覆盖。
- 租户成员可只读查看有效策略、来源及 Provider 状态。
- Worker 领取 Run 并执行策略校验；用户请求不能提交 Provider、宿主路径、镜像或租户身份。
- 受信 Worker 模式只适用于固定能力白名单；代码、命令、Workspace、MCP 和未审核工具需要沙箱。

## 架构与流程

~~~mermaid
flowchart LR
  U[用户请求] --> A[认证与 Conversation 授权]
  A --> R[创建 Run 并固定策略快照]
  R --> Q[MySQL Worker claim]
  Q --> P[策略/能力校验]
  P -->|受信固定能力| W[Worker 受限执行]
  P -->|必须沙箱| L[scope 租约与额度检查]
  L -->|scope/额度忙| Q
  L -->|可创建或复用| S[SandboxProvider]
  S --> X[Runtime 沙箱执行]
  X --> C[收集结果、释放 Workspace 与 Sandbox 租约]
  C --> G[TTL 回收器销毁空闲实例]
~~~

提交后，RunSnapshot 固定策略 revision、reuse scope、Provider/runtime、资源限额和策略摘要。claim 查询会跳过已有活动 sandbox scope、超出用户/租户额度的 Run，以及 Workspace 被其他 Run 租赁的 Run。Runtime 开始前还要原子取得 Workspace 与 Sandbox fencing lease。失联 Worker 的 token 过期后先被递增 fencing 并转为 STOPPING，不能继续提交事件或写文件。

## 数据模型

| 对象 | 归属与用途 | 关键字段/约束 |
|---|---|---|
| tenant_execution_isolation_defaults | platform + tenant；租户管理员的当前默认策略修订 | policy_version 单调递增；policy_json 不含凭据或宿主路径；created_by 关联租户用户 |
| deployment_runtime_config_versions | platform + tenant + deployment + config_version；保存不可变 Deployment 覆盖 | execution_isolation_policy_json 为 NULL 时继承租户默认；非 NULL 时固定精确策略映射 |
| RunSnapshot | platform + tenant + Run | 完整 execution_isolation_policy、sandbox_scope_key_hash、sandbox_owner_user_hash、sandbox_policy_fingerprint 固定于 snapshot_json |
| sandbox_instances | platform + tenant；Provider 实例/租约及复用状态 | scope 唯一键=(tenant, scope_type, scope_key_hash, policy_fingerprint)；policy_version 固定策略修订；worker lease 有 fencing_token、lease_expires_at；实例数按 user/tenant quota 原子检查 |
| conversation_workspaces | platform + tenant + Conversation | 文件持久生命周期独立于容器；Runtime 仅在有效 Run lease 中写入 |

scope 哈希使用长度前缀编码再做 SHA-256，不保存原始用户/Conversation ID 作为复用键。目标策略中，PER_USER 把同一 tenant/user 的不同对话放入同一运行时信任范围；该用户作为参与者的全部 Conversation 工作区以不同子目录加入沙箱，运行状态和文件可跨对话共享，UI 必须明确提示，目录仍各自独立。组装工作区时由服务端按认证 user_id 查询并复核参与者关系；禁止将同租户其他用户的目录加入。PER_CONVERSATION 隔离对话；PER_RUN 每轮新建。用户和租户标识都不能由请求体覆盖认证上下文。

实现状态：`prepare_claimed_sandbox` 已按 Run 提交者的认证 user_id 枚举并再次校验其参与者 Conversation，只授权存在且有效的工作区；PER_USER Run 按 workspace_id 排序取得全部工作区 lease，任一冲突即释放部分 lease 并排队。Provider 将工作区同步到 `/workspace/<workspace_id>` 独立目录，Harness 通过 `workspace_list` 和 `<workspace_id>/<相对路径>` 访问；每个目录使用自己的操作策略、扩展名、容量/数量配额和 fencing token。当前用户以外的租户/用户工作区以及已移除参与者工作区不进入授权映射。复用 Sandbox 前清理授权列表之外的旧目录。跨 Conversation Run 暂不暴露 delete/restore（tombstone 尚未跨 Provider 同步）；共享目录变更各自更新文件清单，不并入当前 Run 的产物发布。

V017 在 deployment_runtime_config_versions 增加中文注释字段 execution_isolation_policy_json，并创建两个带表级/列级中文 COMMENT 的表。迁移唯一来源是 docs/migrations/V017__execution_isolation_policies.sql；向前 migration 保留历史 V001–V016 文件校验和。rollback SQL 仅可用于 disposable database 演练。

## API 与策略配置

### 查询/保存租户默认

- GET /api/v1/execution-isolation-policy/tenant：成员可读，返回 policy_version 与 policy；未配置时返回 null，服务端有效默认是 SANDBOX_REQUIRED/AUTO。
- PUT /api/v1/execution-isolation-policy/tenant：仅管理员可写，要求 expected_policy_version；成功单调递增版本，旧 RunSnapshot 不变。无效策略返回 422，版本冲突返回 409。

### 查询/保存 Deployment

- GET /api/v1/deployments/{deployment_id}/runtime-config：成员可读。除当前 revision 外返回 effective_execution_isolation_policy、来源 (DEPLOYMENT_OVERRIDE/TENANT_DEFAULT/PLATFORM_DEFAULT) 和 tenant_execution_isolation_policy_version。
- PUT /api/v1/deployments/{deployment_id}/runtime-config：仅管理员可写，使用 expected_config_version 乐观并发控制。execution_isolation_policy 为 NULL 表示继承；配置覆盖会写入新不可变修订。所选 Provider 未部署/未通过验收时返回 SANDBOX_PROVIDER_UNAVAILABLE (409)。
- GET /api/v1/sandbox-providers：返回服务端探测的 provider_kind、runtime_class、available/draining/unavailable、理由和能力，不接受客户端自报状态。

策略模式：

- TRUSTED_WORKER：必须带固定受信能力 allowlist；运行时实际工具必须逐项匹配，且无 Workspace、MCP、任意代码/命令、依赖安装或非只读工具。
- SANDBOX_REQUIRED：Runtime 只能进入已验收并标为 available 的 Provider；Provider 不可用时不允许退回宿主机执行。
- 复用策略：PER_USER、PER_CONVERSATION、PER_RUN；每用户和每租户并发上限、空闲 TTL、CPU、内存、时长和网络策略均进入 RunSnapshot。

## 状态

Provider：available → draining → unavailable。available 需要目标 Provider 已部署、健康检查通过、Runtime 真正在该 Provider 执行，且取消/配额/回收已验收。仅 Docker Engine 可访问不足以启用 Docker Run。

Sandbox instance：

~~~text
PROVISIONING → RUNNING → IDLE → STOPPING → STOPPED
      |            |        |       |
      +----------> FAILED   +------> UNKNOWN
~~~

Provider 创建/启动失败转 FAILED 或 UNKNOWN；lease 过期先 fencing 并进入 STOPPING；只有停止/销毁确认后转 STOPPED 并释放容量。Run 状态沿用 QUEUED/STARTING/RUNNING/FAILED/CANCELLED/UNKNOWN；scope 或额度忙时仍为 QUEUED。

## 凭据与审计

策略 JSON、RunSnapshot 和 sandbox_instances 不保存 Secret 明文。Docker Provider 不把 Worker 的 MySQL 凭据、Docker socket 或整个 Worker 数据目录传入容器。DeepSeek Run 的模型 endpoint 在沙箱内改为 loopback relay；Provider 通过有界 Runtime IPC 将模型请求送回 Worker。Worker 按 RunSnapshot 固定的 ModelRoute 校验 API path 与 model id 后访问该 endpoint，并只向上游注入配置凭据；容器侧传来的 Authorization 会被丢弃。egress lease 绑定当前 Runtime 运行期限，Run 结束、超时或 IPC 关闭时撤销，idle Sandbox 不保留模型凭据；请求/响应正文仅在当前 IPC 内存中流转，不写日志、sandbox disk 或审计。

模型代理只允许固定 ModelRoute 协议和 endpoint path，不接受沙箱提供的 host、model id 或 redirect。模型请求最大 16 MiB，响应最大 16 MiB；upstream 连接使用 TLS 验证，错误响应只回稳定类别，不回显 Secret、host 或原始 provider 响应。当前 Harness Sandbox 拒绝未完成 command/cwd 映射的外部 MCP Profile。Docker runc 的本地端到端集成验证了 Worker egress mock 收到模型凭据、容器 Env/Workspace 不含该凭据；Runtime execution attestation 默认关闭，远端 production ModelRoute 需在隔离 Controller 上完成网络与路由验收后才允许启用。

审计/日志仅记录策略 revision、执行模式、reuse scope、provider/runtime、worker、sandbox opaque ref、配额等待、租约和稳定错误码；不记录 prompt、文件正文、Secret 或宿主绝对路径。

## 已验证与未验证

已验证：

- 执行策略领域校验、tenant/default CAS API、Deployment override/read-only API 的离线测试。
- Sandbox scope 哈希、user/tenant quota、fencing、空闲 TTL 的 Fake 仓储测试。
- MySQL disposable schema 链 V001–V017、V017 中文注释/租户键、sandbox scope claim 排队、deferral、重用及失联 fencing。
- Docker Provider lifecycle 参数、安全标志、runtime availability 和 idempotent destroy 的 Fake CLI contract test。
- PER_USER Workspace 工具覆盖两个授权目录的列举、跨目录读写/编辑、目录级配额、陈旧 fencing token、未授权 workspace 拒绝及共享模式删除能力隐藏；Docker runc Run 集成把文件写入第二个已授权 Conversation 并回收到对应的独立宿主工作区。
- Kubernetes Provider 的 Pod/NetworkPolicy manifest、`runsc` RuntimeClass、securityContext、NetworkPolicy 默认拒绝及授权 Workspace 文件同步单元 contract test；kind v1.35.8/containerd 2.3.4 上的三项真实集成测试通过。Kubernetes Runtime execution attestation 仍默认关闭。
- kind 两节点 `runsc` 集成：同一 PER_USER Pod 可读取两个显式同步授权的 Conversation 工作区；独立 PER_CONVERSATION Pod 对另一个 Conversation 文件读取失败。NetworkPolicy 入/出站被阻断，移除策略后访问恢复。
- kind Worker 节点失联演练：Pod 调度到 worker 后停止节点，Node Ready 转为 Unknown、Pod Ready=false、Provider inspect=UNKNOWN；恢复节点后完成停止、destroy 和 NetworkPolicy 清理。
- MySQL sandbox scope 集成覆盖跨租户引用按 not-found 拒绝、用户/租户并发上限、同 scope 复用、过期租约 fencing；Run idempotency 测试验证 replay/conflict。
- Linux Docker Engine 29.10.2/DinD 注册 gVisor `runsc release-20261207.4` 后，受限 Alpine 与平台 Python/Harness Adapter Fake Engine Run smoke 通过。
- Backend Dockerfile 的 kubectl v1.35.8 按 arm64/amd64 官方 SHA-256 分别校验；临时镜像构建后版本探针通过。
- 同一临时 Docker Engine 下真实 `DeepSeekHarnessEngine` + loopback model mock 在 runc/runsc 都未启动：`node-addon-require-builtin-linux-arm64-gnu` native binding 缺失；升级临时镜像为 `deepseek-harness-sdk/runtime-bin==0.2.3a3` 仍复现。当前 arm64 的实际业务 Runtime 不可运行，详细复验记于[SDK 验证](sdk-validation.md)。
- 本机 Docker runc 临时容器创建/启动/停止 smoke：只读 rootfs、network=none、drop ALL capabilities、256 MiB memory、128 PID、非 root 65532；容器已销毁。
- Docker runc 真实 Harness Runtime IPC 集成：Worker `HarnessRuntimeAdapter` 将 RunRequest 交给固定沙箱入口；沙箱 loopback 请求经 Runtime IPC 回到 Worker 的 Run-scoped ModelRoute egress lease。Workspace `workspace_create` 写回当前授权目录，第二 Conversation 文件不存在于沙箱；upstream mock 收到凭据，容器 Config.Env/文件和 Runtime 结束后的新进程都不可见该凭据。

未验证：

- 当前 Compose MySQL/Docker 环境没有 Docker CLI/socket，Docker Provider 不可在该栈创建容器；目标隔离 Controller 上的本地 Runtime IPC 已在 runc 集成测试通过，`runtime_execution` attestation 默认关闭。
- Docker Desktop 主 Engine 上注册 runsc 和目标生产 Linux Docker 主机的兼容性；临时 DinD 的实验不证明主 Engine 已启用该 Runtime。
- 完整真实模型/Harness Runtime 在 Docker `runsc`/Kubernetes 内的 Runtime IPC、网络代理和取消/节点失联兼容；目前只有 Docker runc 同机 Runtime IPC 集成通过。
- 生产 Kubernetes 集群的 namespace ResourceQuota/RBAC 绑定和多节点故障回收演练；当前在临时双节点 kind 集群完成节点失联/恢复、Provider 状态 UNKNOWN 与孤儿 Pod 清理实测。
- CubeSandbox 自建/远端 API 集成和 KVM 目标环境安全验收。
- 外部 MCP Profile 的 command/cwd/Secret 映射及业务凭据代理尚未接入；Run ModelRoute 通过 Worker 的内存 egress lease 按需注入上游 Secret，不能将长期凭据注入 Sandbox Env 或文件。

## 验证命令

本机环境探测（2026-12-14）：Docker Desktop 主 Linux Engine 仍只注册 runc，宿主 `/dev/kvm` 不存在。临时 kind v1.31.4/containerd 1.7.24 节点与新版 gVisor shim v3 不兼容（实测 `unsupported shim version (3)`）；kind v1.35.8/arm64 节点（Linux 6.10.14、containerd 2.3.4）安装并校验官方 gVisor `release-20261207.4` 后，runsc RuntimeClass Pod Ready。真实 kind 集成验证了 Pod 安全上下文、RuntimeClass、CPU/内存限制、NetworkPolicy 入/出站默认拒绝、Workspace 文件进出、Pod 停止及 orphan Pod/NetworkPolicy 清理；移除 NetworkPolicy 后双向访问恢复。隔离 Docker Engine 29.10.2/DinD 也注册 runsc 并运行了受限 Alpine 与平台 Python/Harness Adapter Fake Engine Run smoke。Docker runc 上的 Harness Runtime IPC + Worker 模型代理另有真实集成测试，但尚未在 runsc/Kubernetes 上复验。相同 Alpine digest 暖缓存 Docker 容器各执行五次，create-to-exit 中位数为 runc 0.1473 秒、runsc 0.1576 秒；`docker stats` 的平台 Python/Harness Adapter smoke 容器内存为 runc 19.41 MiB、runsc 30.26 MiB。该微基准只作兼容与大致开销观察：不包含并发负载或 Docker Desktop 主 daemon 运行时，也不包含 runsc Sentry/Gofer 的完整节点资源核算，不能作为生产性能结论。Provider Runtime execution attestation 默认关闭。

## CubeSandbox Provider 评估（2026-12-14）

根据 [CubeSandbox 本地构建部署指南](https://cubesandbox.com/zh/guide/self-build-deploy)、[E2B 兼容性说明](https://cubesandbox.com/zh/guide/e2b-compatibility)、[生命周期文档](https://cubesandbox.com/zh/guide/lifecycle)、[API 鉴权文档](https://cubesandbox.com/zh/guide/authentication)、[Volume 文档](https://cubesandbox.com/zh/guide/volume) 和[出网安全代理文档](https://cubesandbox.com/zh/guide/security-proxy)，完成接口/部署边界评估：

| 范围 | 官方能力与已知边界 | 本平台接入要求 / 决策 |
|---|---|---|
| 创建与 SDK | 提供 E2B 兼容 REST API（本地部署示例监听 3000），有 Python/Go/Node SDK；创建、连接、查询、命令、文件、销毁等主要 API 有兼容性矩阵，部分行为存在差异。 | 后续可实现独立 `CubeSandboxProvider`，用平台固定模板映射 `create/start/inspect/stop/destroy`；不得让租户提交模板 ID、镜像、timeout 永不过期选项或任意 SDK 参数。实际版本需固定并通过 contract test。 |
| 生命周期与状态 | SDK 提供空闲 timeout、手动 pause/connect/kill；暂停会保留进程内存、文件系统和部分本地连接，`kill` 才销毁快照。空闲 timeout 与 E2B 固定到期语义不同，API 并发生命周期冲突可能返回 503。 | PER_USER 复用等同于同一用户信任域共享运行内存和状态；PER_CONVERSATION 必须使用独立沙箱/独立存储授权。控制面要将租约、TTL 与 Cube 空闲窗口对齐，销毁操作需幂等重试并保留 fencing。 |
| 硬件和部署 | 自建指南要求 Linux 裸机、启用 KVM、x86_64/aarch64、Linux 内核至少 5.4、root 安装；推荐 8 核/16 GB。CubeMaster/Cubelet/CubeShim 等组件以宿主进程运行，MySQL/Redis 等由 Compose 管理，不是把现有 Docker Engine 当成一个普通容器后端。 | 当前开发环境没有 `/dev/kvm`，不能在此验收 VM 隔离、资源开销和节点回收；生产前需单独准备裸机验收节点、核对架构/内核并完成威胁建模。 |
| 文件与持久化 | Sandbox Files API 可读写文件；Volume 独立于沙箱生命周期，可跨多个沙箱挂载，克隆也可能共享同一 Volume。快照/回滚不一定回滚外置 Volume 内容。 | 每个 Workspace 必须由平台映射到独立受控 Volume 或经过校验的文件导入/导出通道；默认只挂载获批 Conversation 的目录。不得复用共享 Volume 实现 PER_CONVERSATION。恢复/回滚后需以 manifest revision 检查工作区一致性。 |
| 网络和凭据 | 提供出站网络规则和 CubeEgress 凭据注入；Secret 可留在运维代理侧、不进入沙箱环境变量/文件/进程。部分 E2B egress_proxy/IAM transform 参数不兼容。 | 配置默认拒绝出网；只通过平台管理的代理授予按 Run 限时模型访问。Cube API Key 仅由后端 Provider 保存，绝不下发给 Worker Run 或沙箱。 |
| API 授权 | 可用 `AUTH_CALLBACK_URL` 做 API 请求授权；未配置回调和 `CUBE_API_KEY` 时默认无需凭证。静态单 Key 模式不能区分调用方或按资源授权；鉴权回调只收到请求头/路径/方法，不收到请求体。 | 禁止无鉴权部署或所有租户共用静态 Key 直连。需要由平台身份换取短期 Provider token，鉴权回调同时校验租户、sandbox resource、HTTP method 与 path；若不能建立资源级授权，Provider 必须维持 unavailable。 |
| 运维和回收 | 自建部署由平台组件、宿主进程、代理、数据库/缓存和可能的 Volume 插件共同组成；卸载可能删除运行数据/快照/Volume。提供健康检查及分组件日志。 | 需定义集群/节点不可达、API 503、token 过期、孤儿 VM、快照/Volume 清理和灾备演练；不能把卸载或 `kill` 当作可回滚清理。生产接入前需完成备份恢复和告警验收。 |

**评估结论：** CubeSandbox 是可行的独立 VM Provider 候选，不等于 Docker Provider 的 RuntimeClass。当前无 KVM 裸机、无 CubeSandbox API、无平台短期鉴权回调与 Volume 映射，因此不实现 Provider 接入、不允许保存选择，注册状态必须是 `unavailable`。启用前置条件：Linux/KVM 目标节点、固定 SDK/API 版本兼容测试、按平台身份隔离的 Provider 鉴权、短期凭据代理、Workspace Volume 授权、网络默认拒绝、停止/销毁故障回收和多租户对抗测试全部通过。

Kubernetes 集成测试需使用明确废弃的多节点集群（kind v1.35.8、containerd >=2.0），每个可调度节点均安装 runsc，使用可执行策略的 NetworkPolicy CNI，预加载固定摘要的 Alpine 测试镜像，并配置 `runsc` RuntimeClass 和受限 kubeconfig/RBAC。控制器需要在沙箱 namespace 内创建/读取/删除 Pod、exec Pod、创建/删除 NetworkPolicy，并只读获取集群级 RuntimeClass；故障测试会停止并重启选定的 kind Worker 容器，不得指向共享或生产集群。

~~~bash
cd backend
python -m pytest tests/test_execution_isolation_policy.py tests/test_sandbox_repository.py tests/test_sandbox_lifecycle.py tests/test_docker_sandbox_provider.py tests/test_sandbox_provider_registry.py tests/test_run_worker.py -q
python -m pytest tests/test_kubernetes_sandbox_provider.py -q
AGENT_PLATFORM_KUBERNETES_TEST=1 AGENT_PLATFORM_KUBERNETES_TEST_RUNTIME_CLASS=runsc AGENT_PLATFORM_KUBERNETES_TEST_NAMESPACE=agent-platform-sandbox AGENT_PLATFORM_KUBERNETES_TEST_IMAGE='<preloaded-image@sha256:digest>' AGENT_PLATFORM_KUBECTL_KUBECONFIG='<disposable-kubeconfig>' python -m pytest tests/integration/test_kubernetes_sandbox_provider_kind.py -q
AGENT_PLATFORM_KUBERNETES_TEST=1 AGENT_PLATFORM_KUBERNETES_FAULT_TEST=1 AGENT_PLATFORM_KUBERNETES_TEST_NAMESPACE=agent-platform-sandbox AGENT_PLATFORM_KUBERNETES_TEST_RUNTIME_CLASS=runsc AGENT_PLATFORM_KUBERNETES_TEST_IMAGE='<preloaded-image@sha256:digest>' AGENT_PLATFORM_KUBECTL_KUBECONFIG='<disposable-kubeconfig>' AGENT_PLATFORM_KUBERNETES_FAULT_WORKER_NODE='<kind-worker-container-name>' python -m pytest tests/integration/test_kubernetes_sandbox_provider_kind.py::test_kubernetes_provider_fences_a_lost_runsc_node -q
python -m pytest tests/integration/test_mysql_catalog_repository.py::test_mysql_sandbox_instances_serialize_reuse_and_fence_stale_workers -q
AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE=1 MYSQL_HOST=127.0.0.1 MYSQL_PORT=3309 MYSQL_USER=root MYSQL_PASSWORD='<测试密码>' python -m pytest tests/integration/test_mysql_migration_runner.py::test_v017_execution_isolation_schema_has_chinese_comments_and_tenant_keys -q
~~~
