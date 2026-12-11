# Proposal

## Why

当前员工对话和团队协作工作台只把思考、工具、答复和编排状态呈现为阶段摘要。普通用户可以知道 Run 正在执行或在哪个阶段失败，却无法查看自己有权访问的 Conversation 中模型如何理解任务、为什么调用工具以及在哪一步形成了错误结论，问题定位成本较高。

本变更在保留结构化执行阶段的基础上，引入受控的持久化思考链：普通用户只能查看自己发起或参与的 Conversation 的 `USER_SAFE` 脱敏思考链；租户 owner/admin 可以查看当前租户授权范围内的 `ADMIN_DEBUG` 调试思考链，并管理租户级保存策略。

## What Changes

- 在员工对话和团队协作主时间线中直接展示结构化阶段，不再把思考阶段仅放在折叠的内部详情中。
- 复用加密 ObjectStore 和 RawPayload 能力保存思考正文，MySQL 只保存租户范围索引、引用、哈希、大小、密钥版本、脱敏版本、状态和保留期限。
- 新增租户级思考链保存策略：开关、保留天数、单 Run 大小上限和脱敏规则版本；策略在 Run 创建时固化。
- 新增员工 Run 和团队 Orchestration 的思考链查询/删除 API，并按普通用户、管理员、跨租户身份返回不同权限结果。
- 新增 `USER_SAFE` 与 `ADMIN_DEBUG` 两种服务端展示级别；两者均过滤凭据、SecretRef、隐藏 Prompt、完整工具参数和完整工具返回。
- 普通用户可查看自己发起或参与的员工/团队 Conversation 的脱敏思考链；管理员可查看当前租户有权 Run 并删除调试正文。
- 团队 Router、成员和 Finalizer 的思考链按子 Run 独立呈现，避免不同 Agent 的上下文混淆。
- 增加思考链的 `DISABLED`、`CAPTURING`、`AVAILABLE`、`TRUNCATED`、`UNAVAILABLE`、`EXPIRED`、`DELETED` 状态和幂等/清理行为。
- 提供独立 HTML 原型：`docs/原型/思考链与管理员调试.html`，覆盖普通成员、管理员、员工对话、团队协作和关键异常状态。

## Scope and Non-goals

### 本期范围

- 结构化阶段在员工对话和团队协作主时间线中的可见化。
- 加密持久化思考链、租户级保留策略、脱敏展示级别和后台清理。
- 普通用户自己的 Conversation 权限、管理员租户范围权限和跨租户拒绝。
- 员工 Run、Router Run、成员子 Run、Finalizer Run 的思考链读取和管理员删除。
- API、MySQL migration、ObjectStore 引用、审计元数据、中文文档、独立 HTML 原型和前端组件测试。

### 非目标

- 不把思考链写入普通 Conversation Message、普通 Trace Span、Usage 或审计正文。
- 不展示或保存隐藏 Prompt、SecretRef 明文、API Key、完整工具参数和完整工具返回。
- 不允许普通用户查看无权 Conversation、其他租户或不属于其参与范围的 Run。
- 不依赖某个模型一定返回 reasoning；引擎不支持时仍展示结构化阶段并标记思考链不可用。
- 不新增外部 IM 渠道，不改变既有单员工/团队 Conversation 模式和 Run 幂等语义。

## Capabilities

### New Capabilities

- `controlled-reasoning-debug`: 租户级思考链策略、加密正文索引、展示级别、权限、保留和删除行为。

### Modified Capabilities

- `conversations-and-channels`: 普通用户可见的结构化阶段与参与者范围思考链。
- `execution-observability`: 思考正文从普通 Trace 分离到加密调试对象，新增思考链状态和保留策略。
- `platform-api`: 新增策略、Run 思考链和团队编排思考链 API。
- `agent-team-orchestration`: Router、成员和 Finalizer 子 Run 的独立思考链展示。

## Impact

- 后端 RuntimeAdapter、ControlPlane、RawPayloadStore、权限服务、API schema、路由和 MySQL migration。
- 前端 `ConversationWorkbench`、`ConversationWorkbenchPage`、`TeamWorkbench`、`client.ts`、租户身份和相关测试。
- `docs/思考链与管理员调试设计.md`、`docs/原型/思考链与管理员调试.html` 以及验证记录。
- 原始思考正文只进入加密 ObjectStore；MySQL 只保存引用和元数据，并沿用现有租户复合范围。

## Acceptance Goals

- 普通用户在自己发起或参与的员工/团队 Conversation 中看到结构化阶段，并能展开 `USER_SAFE` 思考链。
- 普通用户读取其他 Conversation、其他租户或未参与团队 Run 的思考链时，API 和 UI 都按资源不存在处理。
- 管理员能够配置保存策略、读取租户范围内有权 Run 的 `ADMIN_DEBUG` 思考链，并提前删除正文。
- 策略关闭时新 Run 不创建思考链对象；引擎无 reasoning、对象存储故障、截断、过期和删除都有明确状态。
- Router、成员、Finalizer 思考链按子 Run 关联，普通用户不会看到混合顺序或错误归属。
- HTML 原型与实现使用同一字段文案、状态语义和视觉令牌；窄屏仍可操作。

## Prototype Baseline

实现必须对照 `docs/原型/思考链与管理员调试.html`，并沿用既有 `docs/原型/海豚调度员工工作台.html`、`docs/原型/agent团队群聊.html` 和 `frontend/src/styles.css` 的布局与视觉令牌。
