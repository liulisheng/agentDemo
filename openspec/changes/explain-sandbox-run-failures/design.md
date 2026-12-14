# Design

## Context

参见 `proposal.md` 与 `specs/conversations-and-channels/spec.md`。Run API 已返回稳定的 `error_category`；员工工作台已查询 Run 和 Trace，并在状态标签中显示“执行失败”。当前视图只把错误摘要用于工具 Trace，Run 级 `error_category` 没传入时间线映射；沙箱预留失败发生在 Runtime/Trace 创建前，因此可能只剩通用状态标签。

## Goals / Non-Goals

**Goals:**

- Run 失败时主时间线始终展示脱敏、可理解的原因和下一步。
- 明确说明任务是否已经进入 Runtime；`SANDBOX_PROVIDER_UNAVAILABLE` 表示任务尚未执行。
- 兼容无 Trace、Trace 加载失败和未知错误类别。

**Non-Goals:**

- 不改变 Run 状态、调度/重试策略、沙箱 Provider 可用性或宿主机回退规则。
- 不新增 API 字段、表、migration、自动重试按钮或错误详情查询入口。
- 不展示原始异常文本、模型响应正文、凭据、Prompt、租户私有配置或宿主路径。

## Decisions

### 失败摘要作为独立主时间线事件

`ConversationWorkbenchPage` 在 Run 终态查询中读取 `RunDetails.error_category`，并为 FAILED Run 生成一条独立的失败摘要事件，插入主时间线。该事件不依赖 Trace span，使用 `role=alert` 和现有失败色板；Run 状态标签仍保留“执行失败”。Trace 内的安全排查步骤继续在折叠的运行日志中显示；即使没有 Trace，也保留“查看运行日志（0 条）”入口并解释当前没有额外诊断记录。

不把失败摘要写入 ASSISTANT Message：错误类别来自平台执行状态，不是员工答复；重复写入 Conversation 消息会改变历史、搜索和重放语义。

### 固定错误码到文案映射

UI 只对 `error_category` 做精确白名单匹配，返回本地常量文案，不直接拼接服务端错误正文。首批映射：

| 稳定类别 | 用户说明 | 下一步 |
|---|---|---|
| `SANDBOX_PROVIDER_UNAVAILABLE` | 沙箱执行环境当前不可用；任务尚未执行，也没有回退到 Worker 宿主机。 | 联系管理员完成沙箱后端部署和验收，再重新提交。 |
| `SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED` | 当前沙箱不支持此任务需要的执行能力；任务没有在 Worker 宿主机执行。 | 联系管理员检查后端能力和员工运行策略。 |
| `ENGINE_CONFIGURATION_REQUIRED` | 员工运行配置暂不可用，任务未能完成。 | 联系管理员检查 Engine、ModelRoute 和租户凭据配置。 |
| `SANDBOX_RUNTIME_EXECUTION_FAILED` | 沙箱内执行失败，未生成可用结果。 | 展开运行日志查看脱敏步骤；确认操作安全后可重新提交。 |
| 未知或缺失 | 本轮任务执行失败，当前没有可展示的详细原因。 | 展开运行日志，或联系管理员排查。 |

消息在“失败原因”和“下一步”两个文本区域呈现，不把错误码作为唯一用户提示。`UNKNOWN` 保持现有“结果待对账”文案，避免建议用户立即重放不确定结果。

### 加载和权限边界

- 如果 Run status 已是 FAILED，但 Run 详情仍在加载或请求失败，先展示通用失败摘要；详情读到后替换为类别专属摘要。
- 仅使用当前已授权 Conversation 的 Run 查询结果；沿用现有 API 的 tenant/participant 授权，不增加跨租户查询。
- 如果没有当前 Run，或状态不是 FAILED，不渲染失败摘要。重复渲染同一 Run 时使用稳定事件 ID，避免复制事件。

### 原型与实现映射

原型：`docs/原型/员工对话失败反馈.html`。该独立静态页面沿用 `docs/原型/员工对话执行进展.html` 的 Pine 色板、员工工作台三栏结构、时间线、运行日志折叠区与窄屏断点。实现映射：原型中的 Run 状态与失败摘要对应 `ConversationWorkbenchPage` 时间线事件；原型的错误类型切换器只切换演示状态，不连接真实服务。失败事件复用 `ConversationWorkbench` 的 event 结构和既有失败色板，不新增全局视觉令牌。

### 架构与流程

```mermaid
flowchart LR
  API[Run API: status + error_category] --> Page[ConversationWorkbenchPage]
  Trace[Trace API: spans, may be empty] --> Page
  Page --> Map[稳定错误码白名单映射]
  Map --> Alert[主时间线失败摘要]
  Trace --> Log[折叠运行日志]
  Alert --> User[当前 Conversation 授权参与者]
  Log --> User
```

```mermaid
sequenceDiagram
  participant API as Run API
  participant UI as 员工工作台
  participant Trace as Trace API
  API-->>UI: FAILED + error_category
  UI->>UI: 按白名单生成失败摘要
  UI-->>用户: 立即显示原因、执行影响和下一步
  UI->>Trace: 读取同一 Run 的 Trace
  Trace-->>UI: spans 或空列表/读取错误
  UI-->>用户: 运行日志可折叠查看；空 Trace 不隐藏失败摘要
```

## API 与状态

- Run API 保持现有 `id`、`status`、`error_category` 字段，不增加端点或持久化字段。
- Run 查询失败时，使用 Run list 中已有状态显示通用摘要；Run 详情成功后依据 `error_category` 更新文案。
- Trace 为空仍然显示摘要。Trace 请求失败只影响运行日志，不得清除失败原因。
- `FAILED`、`UNKNOWN`、`CANCELLED` 使用不同现有状态语义；本 change 仅细化 `FAILED` 的诊断说明。

## 权限和凭据边界

- Run 与 Trace 的租户/Conversation 授权保持不变。界面只处理已授权 API 响应。
- 不暴露 `DomainError.message`、Python/OS exception、SecretRef、模型凭据、Prompt、模型请求/响应正文或宿主绝对路径。
- 未知错误类别只能进入固定通用文案，不能回显原始字符串。

## 异常、重试和幂等

- 失败摘要是只读展示，不触发重试、重新调度或新 Message。
- 相同 Run 的刷新/轮询使用 `run-failure-<run_id>` 稳定 key，替换而非追加重复摘要。
- FAILED 的安全重试建议只作为文案；本期不自动执行。UNKNOWN 不提供立即重试建议。
- Run API 初始加载错误时保留已有列表状态；Run details 和 Trace 后续恢复后更新摘要。

## 数据模型、审计和 Trace

没有数据库或 API schema 变化。使用现有 `RunDetails.error_category`；Trace 继续保存脱敏内部步骤。此处的用户友好文案只在前端生成，不写入 Run、Message、Trace、Usage 或审计，以避免持久化错误翻译和重复历史。

## 迁移和回滚

无数据库 migration。发布 Frontend 静态资源与 API 兼容即可。回滚时恢复上一个 Frontend 镜像；现有 Run 数据及错误类别不变。

## 风险与权衡

- [错误码映射可能漏掉新类别] → 新类别自动落到安全通用文案；新增稳定类别时补映射与测试。
- [“任务尚未执行”仅适用于 Provider 预检失败] → 只在 `SANDBOX_PROVIDER_UNAVAILABLE` 文案中作此断言；其他类别不推断执行阶段。
- [运行日志本身加载失败] → 主时间线摘要不依赖 Trace，仍提供明确的排查建议。

## 已验证和未验证

已验证：Run API 已返回 `error_category`；`SANDBOX_PROVIDER_UNAVAILABLE` Run 的 Trace 可为空，当前工作台未消费该字段。现有员工对话原型与 React/CSS 已读取。

未验证：当前 Run 故障模式的服务端到浏览器人工演练。已通过 React 测试、JSDOM 原型交互、CSS 响应式断点结构检查和 HTML/脚本解析验证；本机浏览器安全策略拒绝打开原型 `file://` URL，因此未做实际视口截图检查。
