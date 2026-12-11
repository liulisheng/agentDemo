# provider-error-diagnostics Specification

## Purpose

待补充：请说明模型供应商错误诊断能力的目标、适用范围、错误字段白名单和安全边界，以及它与现有执行可观测性能力的关系；该用途说明仍需平台维护者确认补全。

## Requirements

### Requirement: 模型供应商错误安全透传

系统 SHALL 在经 DeepSeek Harness 自定义 provider patch 调用的固定 ModelRoute HTTP 响应失败时，只保留 HTTP 状态码、符合白名单格式的供应商错误码、request id 和平台稳定错误类别；系统 MUST NOT 保存或显示原始响应正文、凭据、请求头、完整端点 URL 或 Prompt。

#### Scenario: 上游返回 503 过载

- **WHEN** DeepSeek Harness 通过固定 ModelRoute 收到 HTTP 503，错误码为 server_is_overloaded，且 Router Run 失败
- **THEN** Run.error_category 为 MODEL_PROVIDER_OVERLOADED，Trace 包含 HTTP 503 和 server_is_overloaded，团队聊天说明模型服务繁忙并建议稍后重试或切换模型
- **AND** router_run_failed 服务端事件只包含安全错误类别、HTTP 状态码和 provider code，团队工作台“执行详情”可查看这些字段

#### Scenario: 上游返回 429

- **WHEN** 固定 ModelRoute 返回 HTTP 429 且当前 Run 失败
- **THEN** Run.error_category 为 MODEL_PROVIDER_OVERLOADED，Trace 保留 HTTP 429 和经过格式校验的供应商错误码

#### Scenario: 其他 HTTP 错误

- **WHEN** 固定 ModelRoute 返回其他 4xx 或 5xx 并导致 Run 失败
- **THEN** 系统使用 MODEL_PROVIDER_ERROR 类别，保留安全状态码和可选 provider code，不显示原始错误正文

#### Scenario: SDK 没有上游状态

- **WHEN** Engine 失败但 SDK 事件和本机捕获层均未提供 HTTP 状态
- **THEN** 系统使用 RUNTIME_EXECUTION_FAILED，不推断 429/503，并在团队聊天提示查看 Trace 后重试

#### Scenario: 凭据和敏感响应内容

- **WHEN** HTTP 请求或错误响应包含 Authorization、Cookie、SecretRef、Prompt 或其他正文
- **THEN** 捕获层只透传请求/响应，不记录这些内容；Trace 和聊天只显示状态码、格式校验通过的 code 与 request id

#### Scenario: SDK 在失败结果中返回诊断正文

- **WHEN** Failed 或 Unknown RuntimeResult 的 text 包含供应商诊断正文或部分错误响应
- **THEN** Run 不保存该 text 或对象引用；错误信息只通过稳定类别和 Trace 安全字段提供

#### Scenario: 租户边界

- **WHEN** 用户读取 Run Trace 或团队消息中的供应商诊断
- **THEN** 系统继续执行既有 Run、Conversation 和租户授权，诊断字段不提供跨租户查询入口

#### Scenario: 取消与超时

- **WHEN** Run 被取消或请求超时，且没有收到供应商 HTTP 错误响应
- **THEN** 系统保留取消或超时类别，不显示 MODEL_PROVIDER_OVERLOADED

#### Scenario: ModelRoute 返回跨主机重定向

- **WHEN** 固定 ModelRoute 返回 3xx 且 Location 指向其他主机
- **THEN** 捕获代理不向 DSH 转发 Location，阻止授权头绕到固定目标之外，Run 使用通用失败类别

### Requirement: Router 状态准确反映计划结果

团队工作台 SHALL 根据编排状态及任务数量显示 Router 计划状态。

#### Scenario: Router 失败且未生成任务

- **WHEN** 编排为 FAILED 且任务列表为空
- **THEN** Router 状态卡显示“执行失败，任务计划未生成”，不得显示“已生成或正在生成计划”

#### Scenario: 规划中或计划已生成

- **WHEN** 编排为 PLANNING、AWAITING_PLAN_APPROVAL 或已进入执行状态
- **THEN** 状态卡分别显示“正在生成计划”、“计划已生成，等待确认”或“计划已生成”

### Requirement: 运行快照完整恢复

Worker SHALL 按已持久化的 RunSnapshot 恢复 Agent 执行上下文，并保留入队时固定的思考链策略和私有提示标记；不得用租户当前策略或默认值替换快照值。

#### Scenario: Router 启用思考链诊断

- **WHEN** 团队 Router Run 入队时 reasoning_policy.enabled=true 且 reasoning_prompt_private=true
- **THEN** Worker 重建快照后两项值保持不变，资源一致性校验通过并可以发起模型请求
- **AND** Run 不得在供应商调用前误报 DEPENDENCY_VALIDATION_ERROR
