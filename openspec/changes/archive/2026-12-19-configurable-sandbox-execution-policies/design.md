# Design

## Context

参见 proposal.md 和 workspaces-and-sandboxes delta。实现后的 DeploymentRuntimeConfigurationDialog 可配置继承/覆盖隔离策略；RunSnapshot 固定有效策略，Run Worker 按 Provider capability 执行固定 Runtime。Docker runc 的本机 Harness Runtime/egress IPC 与多 Conversation Workspace 回收已通过端到端测试；`runtime_execution` deployment attestation 默认关闭。Conversation Workspace 仍由受控 WorkspaceProvider 持久保存，原型沿用 docs/原型/员工Deployment运行配置.html 的租户上下文、表单、按钮、pine 色板和窄屏布局。

本 change 覆盖可运行的策略/API/Worker/Provider/UI；后端 availability 只有完成该后端部署、安全策略和回收验收后才能启用。环境变量或“Docker 已安装”不能单独证明 Run 已隔离。

## Goals / Non-Goals

**Goals:**

- 在员工 Deployment 配置中让管理员选择继承或覆盖执行隔离策略。
- 清晰表达 Worker 无沙箱白名单、三种沙箱复用模式、后端可用性和资源限制。
- 普通成员只读查看有效策略；新 Run 固定策略快照。
- 通过 Run 队列、租约和配额避免同一工作区并发写入及用户沙箱无限增长。
- 提供与 React 实现对齐、键盘可操作、窄屏可读的独立原型，覆盖权限和异步状态。

**Non-Goals:**

- 不将闲置 Conversation 绑定为常驻活动沙箱；只按配置 TTL 保留闲置资源。
- 不把一个用户的沙箱跨 tenant 复用；PER_USER 仍限定在同一 tenant/user 作用域。
- 不允许租户用户提交时自行指定镜像、Provider、宿主路径、凭据或较弱隔离策略。
- 不改变 Conversation 工作区归属：它仍按 Conversation 授权和保留；沙箱运行状态与工作区文件存储分离。

## Decisions

### 配置结构与解析

将策略建模为版本化 ExecutionIsolationPolicy，与 WorkspaceProfile 分开：前者描述执行模式、复用范围、Provider、并发和回收；后者描述文件操作、配额和保留期。Deployment 可继承租户默认，也可固定覆盖版本。Run 创建时将解析后的策略摘要、版本、能力需求和后端选择写入 RunSnapshot；默认后续变更不改写已排队/运行 Run。

解析优先级：平台硬性禁止规则 > 租户安全默认 > Deployment 覆盖。低层配置只能收紧隔离，不能绕过平台硬限制。Provider 能力和状态由服务端返回，不能由浏览器推断。

### 执行模式

- TRUSTED_WORKER 代表无沙箱执行，仅允许服务端白名单中的固定工具/API。不得获得任意 Shell、用户文件、任意代码、依赖安装或未审核插件能力。平台无法证明能力边界时拒绝无沙箱执行。
- SANDBOX_REQUIRED 代表执行必须进入可用 SandboxProvider；失败时排队或稳定失败，不回退宿主机。
- UI 将无沙箱模式说明为受信固定工具模式，而非通用低安全开关。

### 复用范围与资源调度

- PER_USER：同一 tenant/user 的不同 Conversation 共享沙箱运行状态，并可访问该用户作为参与者的全部 Conversation 工作区。每个工作区仍映射为独立子目录，不合并文件；只有按同一认证 user_id 查到且重新校验参与者关系的工作区才能同步。UI 必须明确文件可跨对话读写及运行状态共享；同用户 Run 串行排队，其他用户/tenant 使用不同 Sandbox 实例。
- PER_CONVERSATION：沙箱运行状态按 Conversation 隔离；同一 Conversation Run 串行。不同 Conversation 可并发，但受用户和租户配额限制。
- PER_RUN：每 Run 创建新沙箱；结束后销毁运行环境，按 WorkspaceProfile 独立保留文件。
- 配置并发上限、空闲保留 TTL、CPU/内存/执行时长；闲置 Conversation 不占活动沙箱。达到配额时排队并显示原因。
- Sandbox 生命周期与 Workspace 生命周期分离。复用沙箱期间会保留进程、文件或运行时状态；回收时撤销凭据并销毁。Workspace 按自身策略恢复。

### Provider 与能力模型

SandboxProvider 以统一 opaque handle 抽象 create/start/inspect/stop/destroy。Provider 清单返回 available/draining/unavailable、支持的运行时类型和能力；服务端验证后才允许保存策略。本机 Docker runc 的 Worker Runtime、固定 ModelRoute egress IPC 和多目录 Workspace 进出同步已通过测试；实际部署的 Runtime attestation 仍默认关闭，UI 应显示当前部署不可用并保持排队/失败，不回退 Worker。

Docker+runc、Docker+gVisor (runsc)、Kubernetes Pod（可选 gVisor RuntimeClass）、CubeSandbox 是不同的 Provider/运行时组合，不应混为一个字符串字段。模型分离 provider_kind 与 runtime_class。Kubernetes Pod Provider 有 opt-in kubectl adapter、Pod/NetworkPolicy contract test 和 kind runsc 生命周期/隔离/故障回收集成；Worker Runtime 与模型 egress IPC 尚未在 Kubernetes/runsc 内端到端验收，因此该组合 availability 仍由 Registry 门控为 unavailable。未部署或未验收项只读显示 unavailable 并禁用选择。CubeSandbox 自建依赖 Linux 裸金属/KVM，作为独立 Provider 评估并保持 unavailable。

### 页面与原型映射

原型路径：docs/原型/沙箱执行策略配置.html 与 docs/原型/运行策略独立面板.html。租户默认在现有模型管理“默认运行环境”页的租户作用域配置；Deployment 覆盖仍在员工 Deployment 运行配置弹窗，沿用租户/身份顶部栏、继承/覆盖切换、字段 label、表单控件、提示条、pine 主按钮、边线/圆角和现有窄屏断点。

| 原型控件 | 目标字段/行为 |
|---|---|
| 继承租户默认 / 覆盖员工策略 | 配置来源与编辑权限 |
| 受信 Worker / 必须沙箱 + 受信能力勾选项 | execution_mode 与服务端允许的固定只读 capability 子集；Shell、用户文件和未审核插件显示为禁止 |
| 按用户 / 按对话 / 每轮新建 | reuse_scope，显示跨对话共享状态提示 |
| 沙箱后端 / 运行时 | provider_kind + runtime_class，显示可用性及禁用原因 |
| 用户并发上限 / 空闲回收 | 配额与 idle_ttl_seconds |
| 保存 Deployment 配置 | 乐观版本检查，保存后新 Run 使用新修订 |
| 只读身份 | 隐藏保存控件，仅展示有效配置 |

| 默认运行环境页租户作用域 | 目标字段/行为 |
|---|---|
| 默认作用域选择“租户默认” | 使用现有个人/租户作用域选择器；成员不可修改 tenant default |
| 租户执行隔离默认策略卡 | 显示/编辑 execution mode、reuse scope、固定白名单、Provider/runtime、网络与资源 TTL |
| 保存租户隔离默认 | 使用 expected_policy_version CAS，版本更新只影响新 Run；页面显示保存成功/失败 |

两个原型共同提供正常、加载、空后端、后端不可用、权限只读、保存失败、保存成功的静态交互演示，不连接真实服务、不包含凭据。

### 数据模型、API 与状态

在现有不可变 DeploymentRuntimeConfig revision 上增加 execution_isolation_policy_json，NULL 表示继承租户默认；新建 tenant_runtime_defaults 表保存版本化租户默认策略。新建 sandbox_instances 表记录按 scope 复用的 Provider opaque ref、状态、Run/Worker 租约、fencing token、空闲期限和固定策略版本。RunSnapshot 固定完整解析后的策略，不依赖之后读取配置表。SandboxProfile 保持资源/网络安全限制用途，不塞入策略复用字段。所有新表/字段通过 forward migration 增加中文 COMMENT、租户复合键和 information_schema 验证。

目标 API 读取有效策略和 Provider capability 状态、保存带 expected_config_version 的策略覆盖，并返回策略 revision 与 availability。Run 状态附带 queued_for_sandbox、provisioning、running、idle_reused、reclaiming、destroyed 或稳定失败原因；客户端不提交 sandbox_ref 作为授权凭据。

### 权限、凭据与失败处理

后端从认证身份推导 platform/tenant/user，并检查 Deployment 管理权限；只读成员可看摘要但不能改策略。Run 使用租约与 fencing token。Harness 沙箱不接收长期模型 API key：RunSnapshot 固定 ModelRoute 后，Worker 在本地解析 Secret 并创建内存 egress lease；RuntimeRequest endpoint 在沙箱内固定重写为 loopback relay。沙箱模型 HTTP 请求通过 Provider 双向 stdin/stdout IPC 送回 Worker，Worker 只允许固定 Route 的 POST path/model id，去除沙箱传来的 Authorization 后加入真实上游凭据。请求/响应仅流经内存，日志和 trace 不记录正文/headers。Run 返回、超时、取消或 lease 到期时关闭 tunnel 并清空 lease；Runtime 未知结果时 Worker 销毁 Sandbox，不能复用可能仍有活动请求的实例。路径和 sandbox refs 都视为不可信输入。

```mermaid
sequenceDiagram
  participant W as Worker / egress lease
  participant P as Sandbox Provider
  participant S as Sandbox Runtime
  participant M as 固定 ModelRoute
  W->>P: 固定 RuntimeRequest frame（不含 SecretRef 明文/密钥）
  P->>S: 启动镜像内 runtime_entrypoint
  S->>P: Model 请求 frame（固定 path、model、body）
  P->>W: 有界 IPC 转发
  W->>M: 固定 endpoint/path + Worker Secret
  M-->>W: 模型响应
  W-->>P: Model 响应 frame（不含上游认证头）
  P-->>S: 回环 HTTP 响应
  S-->>P: 标准 RuntimeResult frame
  P-->>W: RuntimeResult
  W->>W: 关闭 egress lease，清除凭据引用
```

Provider 创建超时、不可用或租约丢失时执行幂等 inspect/stop/destroy。若不能证明旧实例已停止，Run 标为 UNKNOWN 并隔离资源，不向新 Worker 自动重放有副作用任务。队列重试以 Run idempotency key 去重。后端不支持策略所需能力时拒绝保存或保持 unavailable。

### 可观测性

记录策略版本、execution mode、reuse scope、Provider/runtime class、worker_id、内部 sandbox 引用、创建/复用/回收耗时、租约/fencing、配额等待、网络拒绝和稳定错误码。日志不记 prompt、文件正文、Secret 或宿主绝对路径。工作台对有权限用户显示 Worker 与沙箱状态摘要。

## Risks / Trade-offs

- [PER_USER 复用让同用户不同 Conversation 可读取彼此的工作区文件、进程和临时状态] → 保存前显示明确共享说明；要求对话级隔离时选 PER_CONVERSATION 或 PER_RUN。Provider 仍隔离不同 user/tenant。
- [无沙箱策略误用于任意工具] → 服务端 capability allowlist；拒绝未知工具、代码和文件权限。
- [容器/Pod 资源不足造成排队] → 用户/租户配额、空闲 TTL、队列反馈和模板预热；不静默降级。
- [后端状态误报可用] → 状态来自健康探测和安全验收门禁；提供 draining/unavailable 与失败回收演练。
- [页面配置让人误解隔离强度] → 明确说明运行状态共享及后端未验证；不向浏览器暴露内部路径和凭据。

## Migration Plan

1. 先应用向前 migration，发布兼容读旧快照与写新策略的后端，再发布配置 UI。
2. 老 RunSnapshot 缺少隔离策略时，只允许已审查的固定能力继续运行；含工作区、MCP 或风险工具的旧 Run 必须进入默认已验收沙箱，否则排队/失败。
3. Docker Provider 初始保持 unavailable，完成受限容器、Runtime RPC、取消/回收和对抗验收后再启用；gVisor/Kubernetes/CubeSandbox 各自独立验收。
4. 回滚时停止新策略写入和 Provider 领取，保留新快照/审计；先通过 Provider 停止/回收运行环境，不迁回宿主机。

## Scope Decisions

- 租户默认策略编辑入口复用现有默认运行环境页的租户作用域；Deployment 可单独继承或覆盖。
- 沙箱内的临时运行状态仅在空闲保留期内存在；回收后销毁。需要跨 Run 保留的文件只通过 Conversation Workspace 持久化，不把 Sandbox HOME 或内存快照作为长期用户数据。

## 验证状态

已验证：读取既有原型/React/CSS；ExecutionIsolationPolicy、租户默认和 Deployment 覆盖 API、RunSnapshot、Worker 白名单、租约/配额/fencing/TTL、MySQL V017 迁移与中文 COMMENT；36 个前端定向测试、64 个后端定向测试、8 个 MySQL 集成测试、Docker workspace 同步集成测试、kind 两节点 v1.35.8/containerd 2.3.4/runsc 集成测试（NetworkPolicy 入/出站、PER_USER/PER_CONVERSATION 文件边界、资源限制、节点失联/恢复和孤儿清理）、Linux Docker Engine DinD 下 gVisor/Harness Adapter smoke 与暖缓存微基准。PER_USER 跨对话工作区已由服务端参与者枚举、独立授权/配额/fencing、全量租约锁定、Runtime 工具路径路由和 Provider 多目录同步实现；Docker runc 实测从 Run 在第二个已授权 Conversation 工作区创建文件并回收到独立目录，未授权第三个 Conversation 不可见。容器复用前会清除授权集合外残留；跨对话模式的 workspace_list 不显示未开放的删除能力。Docker runc 实测 `HarnessRuntimeAdapter → SandboxRuntimeExecutor → Docker Provider → 沙箱固定 Runtime 入口`：RunRequest 通过有界 stdin/stdout frame 执行真实 Python SDK/DeepSeek Harness；Docker socket 和 Worker 数据挂载不可见。模型请求经容器 loopback relay + Provider IPC 到 Worker 内存 egress lease，Worker mock 上游收到真实测试 Secret，容器 Env/文件和 Run 后新进程均不可见该 Secret；lease 完成/取消/超时关闭、expiry 拒绝续用均有测试。Runtime `runtime_execution` attestation 仍默认关闭。原型 HTML parser、脚本语法、TypeScript/Vite build、Ruff、OpenSpec strict validate 与 git diff --check。CubeSandbox API/SDK、KVM、网络、文件/Volume、凭据与运维边界已按官方部署和 API 文档完成方案评估，Provider 保持 unavailable。

未验证/未完成：Sandbox Provider 的 `runtime_execution` 默认关闭，必须另行 attestation。Docker runc 的 Worker IPC/模型代理端到端通过，但 runsc/Kubernetes 尚未运行同一 Worker IPC。外部 MCP Profile 的 command/cwd/凭据沙箱映射当前明确拒绝。PER_USER 多工作区 Runtime 现由 Docker runc 真实集成验证；Kubernetes Provider 的多挂载仍只完成 Provider contract 层验证，需在目标运行时复验。跨 Conversation 模式暂不支持 delete/restore，直到 tombstone 数据纳入多目录 Provider 同步。当前 Docker Compose Worker/API 无 Docker CLI/socket，远端部署需独立配置可信 Controller/Provider。npm CLI 0.2.2-rc.5 与 Python SDK 0.2.2rc2 固定在独立 sandbox 镜像，不进入 Worker/API 镜像。Python SDK wheel 与预发布 runtime-bin 在 runc/runsc 下仍会发生 native binding 错误；不得据此把 Provider 标为默认可用。Docker Desktop 主 Engine 的 runsc Runtime 注册未变更；生产 Kubernetes CNI/RBAC/namespace ResourceQuota 的配置和目标环境运行验收尚待完成；`/dev/kvm` 缺失。临时 Docker/kind 测试不替代目标生产集群/宿主机验收。不可用 Provider 不允许回退到宿主机。

文档/原型验证命令：

~~~bash
python -c "from html.parser import HTMLParser; from pathlib import Path; p=type('P',(HTMLParser,),{})(); p.feed(Path('docs/原型/沙箱执行策略配置.html').read_text())"
node --check /tmp/sandbox-prototype.js
git diff --check
~~~
