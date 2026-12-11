# Proposal

## Why

Router Run 的模型请求遇到 HTTP 503 时，工作台只显示 ROUTER_RUN_FAILED。当前 Harness SDK 将失败收敛为 finish_reason=error，平台没有保存上游状态码和安全错误码，用户无法区分模型服务过载与运行配置错误。Router 状态卡也会在编排失败后继续显示“Router 已生成或正在生成当前团队计划”。

## What Changes

- 对使用 Harness 自定义 provider patch 的固定 HTTP(S) ModelRoute，在 Worker 进程内建立单次 Run 的本机透传捕获层，只提取 HTTP 状态码、安全 provider code 和 request id。
- 将安全诊断字段穿过 Harness Engine、RuntimeResult、Run Trace 和 Run.error_category；429/503 归类为 MODEL_PROVIDER_OVERLOADED。
- 团队聊天给出中文过载原因及重试/更换模型建议；router_run_failed 事件只附安全类别、状态码和 provider code；无法分类的失败显示稳定通用错误。
- 团队时间线的 Router 状态卡依据编排状态和任务数展示失败、规划中、等待确认或已生成计划。
- Worker 按 RunSnapshot 重建 Router 上下文时保留已固定的思考链策略和私有提示标记，避免在模型请求前误判资源漂移。
- 提供静态运维原型 docs/原型/模型服务错误诊断.html。

## Scope and Non-goals

### 本期范围

- HTTP/HTTPS ModelRoute 经 DeepSeek Harness 自定义 provider patch 执行时的 4xx/5xx 安全诊断；重点覆盖 429 和 503。
- 租户授权范围内的 Run Trace 和团队聊天错误摘要。
- Router 失败、无任务计划时的状态卡文案。

### 非目标

- 不自动重试模型请求，不自动切换供应商或模型，不修改 Deployment/ModelRoute 配置。
- 不拦截内置 deepseek-official 默认 provider 或非 HTTP ModelRoute；这些路径保留通用运行时失败类别。
- 不向用户、Trace、日志或数据库写入原始错误正文、Authorization、Cookie、完整 URL 查询、请求/响应头或模型 Prompt。
- 不新增跨租户查询能力、API 路由、数据库表或 migration。
- 不改变成功 Run、取消 Run、工具审批和幂等语义。

## Capabilities

### New Capabilities

- provider-error-diagnostics：捕获、分类、保存和展示模型供应商 HTTP 失败的安全摘要。

### Modified Capabilities

- agent-team-orchestration：Router 失败消息及无计划失败状态展示。

## Impact

- Harness Engine HTTP 透传捕获器和 DeepSeek Engine 结果。
- 后端 RuntimeResult、ControlPlane Trace/Run 错误类别和 TeamTurn 失败摘要。
- RunSnapshot 重建与思考链策略/私有提示固定边界。
- 前端 TeamWorkbench Router 状态卡及对应组件测试。
- 中文设计文档和独立 HTML 原型。
- 无表结构变化；沿用 runs.error_category 和 platform_trace_spans.attributes。

## Acceptance Goals

- 当固定模型端点返回 503 和 server_is_overloaded 时，Run 记录 MODEL_PROVIDER_OVERLOADED，Trace 记录 HTTP 503 与安全 provider code，聊天提示用户稍后重试或更换模型。
- 当端点返回 429 时同样归类为过载；其他 HTTP 失败保留状态码并使用稳定通用 provider 错误类别。
- SDK 未提供 HTTP 状态、用户取消或其他未分类失败时不猜测 503，使用稳定通用运行时失败提示。
- 原始响应正文、请求头、凭据和端点 URL 不进入聊天、Trace、日志和持久化字段。
- Router Run 失败且无任务时，状态卡明确显示计划未生成；PLANNING、等待确认和已生成计划状态使用一致文案。
- 启用思考链诊断的 Router Run 可从持久化 RunSnapshot 原样恢复推理策略与私有提示标记，并继续执行模型请求。
- 原型与 React 使用同一字段文案、状态语义和视觉令牌。
