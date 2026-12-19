# 按能力自动选择执行隔离设计

## 功能与现状

当前 `ExecutionIsolationPolicy` 只有 TRUSTED_WORKER 和 SANDBOX_REQUIRED；Run 能力解析已掌握工具风险、Workspace、MCP 和代码执行信息，受信 Worker 也已有固定只读能力 allowlist。管理员可配置隔离策略，RunSnapshot 保存策略 JSON。见 proposal 与 delta specs。

本期在策略配置中增加管理员显式选择的 `AUTO_CAPABILITY`。纯模型推理使用专用审核能力 `model.inference`；只有解析结果完整且全部能力在静态审核 allowlist 中、没有 Workspace/MCP/代码/依赖安装/副作用时，解析为 TRUSTED_WORKER；其他情况解析为 SANDBOX_REQUIRED。策略未配置时仍按现有默认强制沙箱。

```mermaid
flowchart LR
  A[认证请求与已发布配置] --> B[解析工具/Workspace/MCP/Runtime能力]
  B --> C{策略为 AUTO_CAPABILITY?}
  C -->|否| D[保留显式模式]
  C -->|是| E{全部能力明确且只读?}
  E -->|是| F[固定 TRUSTED_WORKER]
  E -->|否| G[固定 SANDBOX_REQUIRED]
  D --> H[RunSnapshot 固定有效策略]
  F --> H
  G --> H
  H --> I[Worker 再校验 Runtime 与能力]
  I -->|可信且能力匹配| J[受限 Worker]
  I -->|需要隔离| K[已验收 SandboxProvider]
```

```mermaid
sequenceDiagram
  participant U as 用户
  participant A as API/Resolver
  participant W as Run Worker
  participant S as SandboxProvider
  U->>A: 提交 turn
  A->>A: 按认证身份解析实际工具和环境能力
  A->>A: 自动模式只对静态 allowlist 做封闭判断
  A->>A: 固定有效策略、选择模式和规则版本到 RunSnapshot
  A-->>U: 兼容的 QUEUED Run
  W->>W: 校验快照、能力、Runtime trusted-worker 支持
  alt 只读可信能力
    W->>W: 受限 Worker 执行
  else 需要沙箱或能力不可信
    W->>S: 申请符合租户策略的隔离环境
  end
```

## 数据模型、API 与状态

- 管理员配置继续保存在 `tenant_execution_isolation_defaults.policy_json` 或 Deployment 不可变 runtime config JSON；`mode` 新增 `AUTO_CAPABILITY`。不新增表、字段或 migration，因此无 `information_schema` 注释变更。
- RunSnapshot 增加选择策略标记和规则版本；已有记录缺省按旧策略读取。Snapshot 中的 effective policy mode 必须是 TRUSTED_WORKER 或 SANDBOX_REQUIRED，Worker 无需理解 AUTO。
- 租户/Deployment 配置 API 使用现有读写路由、乐观版本和权限边界。新策略作为已有 JSON enum 值返回；错误沿用稳定 validation/provider error。
- Run 创建后策略修改只影响新 Run。Worker 领取时重新验证快照、Runtime 能力和 allowlist；不匹配时禁止 TRUSTED_WORKER 执行。

## 权限与凭据边界

只有租户管理员可修改租户默认和 Deployment 覆盖；成员只读。能力来自服务端已发布 Employee/Deployment/Skill/Tool 配置，不采纳客户端能力声明、用户提示词或模型输出。模型 Secret 仍仅由现有 Worker egress lease 持有；自动选择不增加凭据、网络和宿主路径访问权。

## 异常、重试、幂等与可观测性

解析缺失、未知工具、无法计算风险时 fail closed 到 SANDBOX_REQUIRED。沙箱无可用 Provider 时保留现有排队/失败行为，不回退到宿主机。重复 turn 返回原 RunSnapshot；不会因重试重新分类旧 Run。RunSnapshot 记录 `selection_mode`、有效模式和规则版本，不记录提示词、凭据或敏感参数。

## 原型与映射

原型：`docs/原型/按能力自动选择执行隔离.html`。展示管理员租户上下文、租户默认和 Deployment 覆盖、自动模式说明、平台固定只读能力清单、示例分类预览、成员只读状态、加载/空/错误/保存成功及窄屏布局；静态演示，不发送请求。React 映射为 `DefaultRuntimeEnvironment` 与 `DeploymentRuntimeConfigurationDialog` 中的隔离策略配置及状态文本，`ExecutionIsolationPolicy` API 值使用同一文案。

## 迁移与回滚

不执行 SQL migration。先部署后端识别 AUTO 策略和 Snapshot 字段，再开放管理员表单；旧策略与旧 Snapshot 行为不变。回滚时隐藏 AUTO 配置并将仍配置 AUTO 的策略解析 fail closed 为 SANDBOX_REQUIRED；不得将 AUTO 当作 TRUSTED_WORKER。

## 已验证与未验证

- 已验证：默认策略仍为 SANDBOX_REQUIRED；auto 分类、resolver 快照重建、租户/Deployment API、跨租户隔离、伪造请求字段忽略、Worker 相关测试通过。MySQL Snapshot 往返、租户组件和 Deployment 键盘交互测试通过；无表结构变化。
- 未验证：真实 Docker/Kubernetes Provider 中分别运行受信 Worker 与沙箱 Run 的端到端行为。HTML/React/CSS 按原型和响应式断点完成代码验收；本轮没有浏览器截图级人工验收。

## 验证命令

```bash
cd backend && uv run pytest -q tests/test_execution_isolation_policy.py tests/test_run_worker.py tests/test_runtime_defaults_api.py
cd frontend && npm test -- --run src/features/runtime-environment/DefaultRuntimeEnvironment.test.tsx
cd frontend && npm run build
openspec validate capability-based-auto-isolation --strict
git diff --check
```
