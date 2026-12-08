# Design

## 功能设计与边界

Harness SDK 当前只向平台返回 finish_reason=error，不能提供上游 HTTP 状态。对会生成 Harness 自定义 provider patch 的 ModelRoute，DeepSeek Engine 将固定 HTTP endpoint 临时改写到 Worker 进程内的 ModelErrorCaptureProxy。代理只绑定 127.0.0.1、使用每 Run 随机路径令牌，并将请求透明转发到 RunSnapshot 中已固定的目标主机。代理不保存请求正文或响应正文，只从失败响应的前 64 KiB JSON 中提取符合格式的 error.code，并提取响应 request id。内置 deepseek-official provider 和非 HTTP ModelRoute 不经过此代理，错误继续显示通用类别。

代理将状态和安全字段放入 ProviderFailure；DeepSeek Engine、HarnessRuntimeAdapter 和 ControlPlane 逐层传递。ControlPlane 写入现有 runs.error_category，并把 HTTP 状态、provider code 和 request id 作为 Trace Span 元数据。TeamTurnService 读取同一 Run 的 Trace，生成团队聊天错误摘要。前端 Router 状态卡按编排状态和任务数显示是否生成了计划。

映射规则：429/503 → MODEL_PROVIDER_OVERLOADED；其他 4xx/5xx → MODEL_PROVIDER_ERROR；没有可验证状态的 FAILED → RUNTIME_EXECUTION_FAILED。取消和超时保留原状态。系统不重试请求，用户仍可在服务恢复后重新规划。

```mermaid
flowchart LR
  DSH[DeepSeek Harness Runtime] -->|固定 ModelRoute HTTP 请求| P[本机 ModelErrorCaptureProxy]
  P -->|透明转发| M[(ModelRoute 端点)]
  M -->|状态码和响应| P
  P -->|ProviderFailure 安全字段| E[DeepSeekHarnessEngine]
  E --> R[HarnessRuntimeAdapter]
  R --> C[ControlPlane Run 与 Trace]
  C --> T[TeamTurnService 失败摘要]
  T --> UI[团队聊天与 Router 状态卡]
```

```mermaid
sequenceDiagram
  participant W as Worker
  participant D as DeepSeek Harness
  participant P as 本机捕获代理
  participant M as 固定 ModelRoute
  participant C as ControlPlane
  participant T as TeamTurnService
  W->>P: 绑定 127.0.0.1、随机路径令牌和固定目标
  W->>D: 以临时代理 endpoint 创建本次 Engine
  D->>P: 模型请求与授权头
  P->>M: 转发请求，不记录请求内容
  M-->>P: HTTP 503，JSON error.code
  P-->>D: 原状态、响应头与响应体
  P->>W: 保存仅含状态码、code、request id 的内存摘要
  D-->>W: finish_reason=error
  W->>C: RuntimeFailure(MODEL_PROVIDER_OVERLOADED)
  C->>C: 保存 Run.error_category 与安全 Trace 属性
  C-->>T: 失败 Run 与 Trace 摘要
  T-->>UI: 中文过载提示和重试建议
```

## 组件映射

- harness-engine/src/harness_engine/model_error_proxy.py：固定目标的本机 HTTP/HTTPS 透传代理；拒绝任意目标、非授权路径和无效响应；响应结束后仅保留安全摘要。
- harness-engine/src/harness_engine/core.py 与 engines/deepseek.py：EngineResult 增加 ProviderFailure；只在失败 Run 上附加代理捕获的诊断；关闭 Engine 时关闭代理。
- backend/src/agent_platform/ports/runtime.py 与 adapters/runtime/harness.py：定义 RuntimeFailure，并把供应商状态映射成稳定类别。
- backend/src/agent_platform/application/resolvers.py：按 RunSnapshot 重建 Router 上下文时原样传递固定思考链策略和私有提示标记；两项属于不可漂移的运行快照，不重新读取租户当前策略。
- backend/src/agent_platform/application/control_plane.py：为 FAILED Run 设置稳定类别并把安全诊断写入 MODEL Trace 属性。
- backend/src/agent_platform/application/team_turns.py：按 Run Trace 生成 Router 用户可见错误摘要。
- frontend/src/features/platform/TeamWorkbench.tsx：按编排状态和任务数显示 Router 失败或计划状态。
- docs/原型/模型服务错误诊断.html：静态展示 503、通用失败、加载、空、成功与只读状态。

## 数据模型

无新增表、字段、索引或 migration。Run.error_category 复用现有 VARCHAR 字段；HTTP 状态、格式校验后的 provider code 和 request id 使用现有 platform_trace_spans.attributes JSON。

本机代理内存摘要结构：

| 字段 | 用途 | 边界 |
|---|---|---|
| category | 稳定平台类别 | 由 HTTP 状态映射，不接受供应商任意文本 |
| http_status | 上游状态 | 仅 400–599 整数 |
| provider_error_code | 上游 code/type | 仅允许 1–64 位字母、数字、点、下划线和短横线 |
| provider_request_id | 支持排查的上游标识 | 仅允许 1–128 位安全字符，可缺省 |

请求/响应正文、authorization、cookie、端点 URL、查询参数、SecretRef、Prompt 和模型输出不得放入该结构。

## API 与状态

不新增 API。Run 查询继续返回 error_category；Run Trace 增加安全模型错误属性；router_run_failed 事件附加错误类别、HTTP 状态和 provider code；团队聊天把安全状态转换成固定中文文案，折叠的“执行详情”显示白名单字段。编排状态卡使用现有 status 和 tasks：FAILED 且 tasks 为空为“执行失败，任务计划未生成”；PLANNING、AWAITING_PLAN_APPROVAL、执行中和成功分别使用明确状态文案。

错误状态：

- MODEL_PROVIDER_OVERLOADED：HTTP 429/503。
- MODEL_PROVIDER_ERROR：其他可观测 HTTP 4xx/5xx。
- RUNTIME_EXECUTION_FAILED：SDK/Runtime 返回失败但无可验证 HTTP 状态。
- 原有取消、超时、配置拒绝和 UNKNOWN 分类保持原语义。

## 权限与凭据边界

- 目标 endpoint 只从租户 RunSnapshot 的 ModelRoute 读取；请求不能通过 path/Host 改变上游目标。
- 捕获代理只绑定 127.0.0.1，使用每 Run 随机路径令牌；不新增对外端口。
- Authorization 等请求头原样转发但不读取、不存储、不记录；若为解析 code 而读取错误正文，仅在请求线程内保留前 64 KiB，完成解析后释放。
- provider code 和 request id 经过格式校验后才可进入 Trace；原始 provider message、URL、headers、Prompt 和响应正文不会进入 API 或日志。
- Failed/Unknown RuntimeResult 的 text 可能来自 SDK 诊断，不写入 runs.result_ref/ObjectStore；只持久化稳定错误类别和 Trace 白名单字段。
- Run Trace 与团队聊天继续使用现有 tenant、Run、Conversation 授权。

## 异常、重试、幂等

- 每个 Engine/Run 使用独立捕获代理；Engine 关闭时停止服务线程和上游连接。
- 上游 HTTP 非成功响应按原状态和响应体返回给 Harness，代理只附加内存诊断；代理本身不重放 HTTP 请求。
- 对 3xx 响应不向 DSH 转发 Location，避免客户端绕过固定目标或把授权头跟随到其他 host；此类 endpoint 使用通用失败类别。
- 对 429/503 不自动重试，避免无意重复模型调用或隐藏供应商限流。
- 成功响应清除此前代理错误摘要，避免把先前失败误归因于后续 Run 失败。
- 代理、SDK 或 Trace 诊断失败不得把原本成功的 Runtime Run 改为失败；没有诊断时使用 RUNTIME_EXECUTION_FAILED。
- Team Router 在入队时固定 reasoning_policy 和 reasoning_prompt_private；Worker 重建快照时必须传入相同值。否则 Run 会在供应商请求前被误报 DEPENDENCY_VALIDATION_ERROR，无法进入本变更的模型错误诊断链路。
- 请求/响应体过大、上游超时、无效 JSON、无效 error code 均只影响可显示诊断字段，不记录原始正文。

## 可观测性

Run 的 MODEL Trace span 包含 platform error_category、上游 HTTP 状态、provider code 和 request id。日志只记录 Run id、稳定类别和状态码；不记录完整模型 URL、请求头或正文。用户聊天错误信息提供后续操作建议，执行详情仍可通过现有 Trace 查看。

## 迁移与回滚

无数据库 migration。回滚应用镜像即可移除代理与新提示；Run.error_category 和 Trace attributes 是已有字段，旧版本会忽略新增属性。回滚不会改变 ModelRoute 配置、消息或任务数据。

## 原型与实现验收映射

- 原型：docs/原型/模型服务错误诊断.html。
- React：TeamWorkbench 的 Router 状态卡根据 orchestration status/tasks 展示状态；失败消息文案由 TeamTurnService 服务端生成，React 按原样显示。
- 后端消息与原型错误文本统一使用“模型服务暂时繁忙（HTTP 503，server_is_overloaded）。请稍后重试或更换模型。”
- 原型只用演示数据，不发出请求；只读角色不显示重新规划操作。

## 已验证项与未验证项

### 已验证

- 故障期间的直接诊断请求观察到 HTTP 503/server_is_overloaded；Harness SDK 原始结果只给 finish_reason=error，不能恢复 HTTP 状态。
- 本地 provider 测试覆盖 503、429、其他 HTTP 错误、无效/敏感 code、chunked 请求、SSE、上游连接失败、跨主机重定向和代理关闭。
- Engine、Runtime、ControlPlane、TeamTurn 的安全错误类别、Trace、事件和消息映射通过后端回归测试。
- 后端回归测试覆盖启用思考链策略和私有提示标记的 RunSnapshot 原样恢复；修复后本机 Docker Router 可越过快照漂移校验。
- Harness 全量 190 passed/6 skipped；Backend 全量 495 passed/86 skipped；Frontend 全量 115 passed；TeamWorkbench 定向 19 passed；前端生产构建通过。
- Ruff、OpenSpec strict、HTML parser 和 git diff --check 通过；无数据库迁移。

### 未验证

- 新代码尚未部署到本机 Docker Compose；当前共享 ModelRoute 未通过新代理再次发起真实模型请求。
- HTTPS 自定义 CA、企业 outbound proxy、Responses/Anthropic 特定 URL 及多并发供应商 Run 尚未做端到端演练。
- MySQL 持久化 round-trip 没有新增集成测试，因为 schema 未改变；全量后端有 86 项测试跳过。
- 浏览器渲染截图受 CUA file:// URL 策略阻止；没有通过本地 server、CDP 或其他浏览器面绕过。

## 验证命令

```bash
(cd harness-engine && python -m pytest tests/test_model_error_proxy.py tests/test_deepseek_engine.py -q)
(cd backend && python -m pytest tests/test_harness_runtime_adapter.py tests/test_run_worker.py tests/test_team_turns.py -q)
(cd backend && python -m pytest tests/test_claimed_run_execution.py -q)
(cd frontend && npm test -- --run src/features/platform/TeamWorkbench.test.tsx)
openspec validate provider-error-diagnostics --strict --no-interactive
python -c 'from html.parser import HTMLParser; from pathlib import Path; HTMLParser().feed(Path("docs/原型/模型服务错误诊断.html").read_text()); print("HTML parser: OK")'
git diff --check
```
