# Tasks

## 1. 执行策略模型与权限

- [x] 1.1 定义版本化 ExecutionIsolationPolicy 及继承/覆盖解析，验证平台限制不可被租户或 Deployment 放宽的领域测试通过。
- [x] 1.2 实现可信 Worker 能力白名单与 SANDBOX_REQUIRED 校验，验证任意代码、命令、用户文件和未知插件不能进入无沙箱模式。
- [x] 1.3 实现 PER_USER、PER_CONVERSATION、PER_RUN 队列键、租约及 fencing 规则，验证同 Conversation 工作区写入串行和跨 Conversation 隔离场景。
- [x] 1.4 实现用户/租户活动沙箱配额、空闲 TTL 与回收状态，验证达到上限时排队、TTL 到期撤销凭据并清理临时状态。
  用户/租户 quota 与 TTL/reclaimer 由 Fake/MySQL repository 测试覆盖；Run 模型 Secret 只在 Worker 内存 egress lease 中解析，容器通过固定 Route IPC 请求模型，Run 完成/超时/取消或 lease 到期均关闭 lease/连接；容器 Env/Workspace 不含该 Secret。单元验证命令：`PYTHONPATH=src python -m pytest tests/test_sandbox_runtime_executor.py tests/test_sandbox_model_egress.py tests/test_sandbox_lifecycle.py tests/test_sandbox_repository.py -q`。Docker runc egress 集成命令：`AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 AGENT_PLATFORM_SANDBOX_TEST_IMAGE=<digest-pinned-image> PYTHONPATH=src:../harness-engine/src python -m pytest tests/integration/test_docker_sandbox_provider.py::test_sandbox_runtime_executor_runs_platform_request_and_discards_run_secret -q`；Worker 假模型确认只在 egress lease 活动期间收到测试凭据。
- [x] 1.5 补充中文数据模型/API/状态文档；如新增表或字段，提供 forward migration、中文 COMMENT 和 information_schema.TABLES/COLUMNS 验证。
- [x] 1.6 实现 PER_USER 跨 Conversation 工作区授权聚合：仅枚举当前用户参与的 Conversation；每个 Workspace 保持独立子目录、操作策略、配额与 fencing lease；并发 Run 锁定全部可访问 Workspace，输出回收后更新各自文件清单。验证当前用户跨对话读写、其他用户/租户和被移除参与者不可见，以及与 PER_CONVERSATION Run 的冲突排队。
  已完成：ControlPlane 按 Run 提交者查询并重新校验参与者工作区，按 workspace_id 顺序申请全量 lease，遇到另一 Conversation 的 writer lease 时释放先前租约并将 PER_USER Run 排队；重试后锁定全部目录。RuntimeRequest 固定授权列表；Docker/Kubernetes Provider 分目录同步；复用前清理授权外残留；Harness `workspace_list` 和路径前缀路由分别执行每目录策略/配额/fencing。额外工作区输出各自更新 manifest，不发布成当前 Run 产物。多目录模式不暴露尚未同步持久化的 delete/restore。单测命令：`cd backend && PYTHONPATH=src python -m pytest tests/test_control_plane_workspaces.py tests/test_sandbox_runtime_protocol.py tests/test_docker_sandbox_provider.py tests/test_kubernetes_sandbox_provider.py -q`（24 passed）、`cd harness-engine && PYTHONPATH=src python -m pytest tests/test_workspace_tools.py -q`（12 passed）。Docker runc 端到端命令：`cd backend && AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 AGENT_PLATFORM_SANDBOX_TEST_IMAGE=agent-platform/sandbox-runtime@sha256:98a55a3b1800932be7b84a7b3638eafd85080249bf74c5c441c8ff5756f64c97 PYTHONPATH=src:../harness-engine/src python -m pytest tests/integration/test_docker_sandbox_provider.py -q`（3 passed）；第二个授权 Conversation 的独立文件回收到对应工作区，未授权第三个 Conversation 不可见。

## 2. Provider 调度与运行安全

- [x] 2.1 完成 SandboxProvider capability/availability 契约和 Docker Provider 生命周期，验证创建、inspect、取消、超时和幂等回收。
- [x] 2.2 将 Run Runtime 执行迁入独立容器并仅挂载授权 Workspace，验证容器不能访问 Docker socket、Worker 数据根或未授权 Conversation 文件。
  Docker runc 集成实测 `HarnessRuntimeAdapter → SandboxRuntimeExecutor → 固定容器入口`，通过真实 Harness Run 和 workspace_create 写回已授权 Conversation Workspace；容器无 Worker 数据卷、Docker socket 和第二 Conversation 文件。验证命令：`AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 AGENT_PLATFORM_SANDBOX_TEST_IMAGE=<digest-pinned-image> PYTHONPATH=src:../harness-engine/src python -m pytest tests/integration/test_docker_sandbox_provider.py -q`。
- [x] 2.3 实现 Worker 队列按有效策略路由和 RunSnapshot 固定，验证沙箱 unavailable 时不会回退宿主机执行。
- [x] 2.4 增加策略版本、Worker、Provider、sandbox 状态、配额等待及回收审计；验证日志不含 Secret、文件正文和宿主路径。
- [x] 2.5 更新后端部署与运维文档，说明 Docker 当前支持边界、未验证 Provider 状态及故障排查命令。

## 3. 管理界面与原型验收

- [x] 3.1 更新独立 HTML 原型 docs/原型/沙箱执行策略配置.html 与 docs/原型/运行策略独立面板.html，逐项覆盖 Deployment 继承/覆盖、租户默认编辑、Worker 只读能力白名单与禁止能力、复用范围、后端状态、并发/TTL、只读及加载/空/错误/成功；验证 HTML parser、内联脚本 node --check 和窄屏可读性。
- [x] 3.2 按原型扩展 DeploymentRuntimeConfigurationDialog 与 DefaultRuntimeEnvironmentTab，逐项对照字段、文案、警示和禁用后端；验证 React 交互测试与 TypeScript/Vite 构建通过。
- [x] 3.3 更新中文配置/API/状态说明及使用角色、租户权限和验收文档；验证原型、React 文案和规格状态语义一致。
- [x] 3.4 验证租户管理员可编辑租户默认和 Deployment 覆盖、成员只读、策略冲突/版本过期/后端不可用能显示可操作错误；运行相关前后端定向测试。

## 4. 多后端与集成验收

- [x] 4.1 在 Linux Docker 上评估 gVisor runsc 兼容性与资源开销，只有完成安全和 Runtime 兼容验收后才标记 capability available。
- [x] 4.2 接入 Kubernetes Pod/Job Provider 和 gVisor RuntimeClass，验证 Pod Security、网络默认拒绝、配额、取消及孤儿回收。
- [x] 4.3 评估 CubeSandbox Provider 的 API/SDK、KVM 硬件、网络、文件、凭据和运维边界；评估完成前保持 unavailable。
- [x] 4.4 运行跨租户/跨 Conversation 越权、PER_USER 状态共享说明、并发上限、节点失联、fencing、故障回收和重复 Run 集成验证，并将实测结果同步至中文文档。
