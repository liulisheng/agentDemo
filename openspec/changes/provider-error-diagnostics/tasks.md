# Tasks

## 1. OpenSpec、设计和原型

- [x] 1.1 添加 proposal、spec、design 和本任务清单；strict validation 通过，场景覆盖 503、429、未知错误、凭据安全、租户、取消、超时和 Router 状态。
- [x] 1.2 创建 docs/模型服务错误诊断设计.md，记录架构、时序、数据/API、权限、错误边界、迁移回滚、已验证和未验证项、验证命令。
- [x] 1.3 创建 docs/原型/模型服务错误诊断.html，使用团队工作台既有视觉令牌，展示 503、通用失败、加载、空、成功、租户和只读状态；HTML parser 通过。
- [x] 1.4 按原型映射实现并验收 Router 状态卡、聊天 alert 和执行详情字段；字段、状态、只读权限和窄屏布局与现有工作台基线一致。

## 2. Harness HTTP 失败捕获

- [x] 2.1 先编写本机 HTTP 503 回归测试并确认失败；代理转发原状态/响应体，只捕获状态、安全 code 和 request id。
- [x] 2.2 覆盖 200 清除旧失败、429、其他错误码、无效 JSON、chunked 请求、SSE 响应、上游不可达、跨主机重定向和代理关闭；body 与 Authorization 不进入诊断摘要。
- [x] 2.3 实现 harness_engine.model_error_proxy：固定目标、回环绑定、随机路径令牌、hop-by-hop 头过滤、请求/响应流转发、失败摘要白名单和线程安全生命周期。
- [x] 2.4 为 DeepSeekHarnessEngine 添加 ProviderFailure 传播测试；失败响应携带安全字段，取消/成功状态不误带过载类别；失败诊断正文被丢弃。
- [x] 2.5 在 EngineResult 添加结构化 ProviderFailure；DeepSeek Engine 关闭时停止代理并清理临时 provider patch。

## 3. 后端 Run、Trace 与 Router 消息

- [x] 3.1 为 HarnessRuntimeAdapter 编写映射测试：429/503→MODEL_PROVIDER_OVERLOADED，其他 4xx/5xx→MODEL_PROVIDER_ERROR，无状态→RUNTIME_EXECUTION_FAILED。
- [x] 3.2 在 RuntimeResult 加入校验过的 RuntimeFailure；ControlPlane 将类别写入现有 runs.error_category，把 HTTP 状态、provider code 和 request id 写入 MODEL Trace attributes，不新增 SQL 字段。
- [x] 3.3 为 ControlPlane 编写内存仓储合同测试，确认错误类别/安全 Trace 字段可恢复，失败 SDK text 不保存；沿用现有 MySQL schema，无 migration。本次未单独启动 MySQL 做新字段校验，因为没有 schema 变化。
- [x] 3.4 为 TeamTurnService 编写过载、其他 HTTP 错误和通用失败消息测试；router_run_failed 事件只保存安全类别、HTTP 状态和 provider code。
- [x] 3.5 先编写启用思考链策略和私有提示标记的 RunSnapshot 重建回归测试；Worker 必须保留快照字段并避免误报 DEPENDENCY_VALIDATION_ERROR。

## 4. 团队工作台

- [x] 4.1 为 TeamWorkbench 覆盖 FAILED 且零任务、FAILED 且已有任务、PLANNING 和 AWAITING_PLAN_APPROVAL 状态文案。
- [x] 4.2 更新 Router 状态卡、失败消息 alert 和折叠执行详情；复用现有错误颜色与布局，只读身份仍不能重新规划。
- [x] 4.3 对照 docs/原型/模型服务错误诊断.html 核对文案、状态、权限和现有 CSS 令牌；组件测试验证提示和执行详情交互。静态原型通过 HTMLParser；浏览器截图受本地 file URL 策略限制，未生成截图。

## 5. 验证与交付

- [x] 5.1 Harness 全量 190 passed/6 skipped；Backend 全量 495 passed/86 skipped；Frontend 全量 115 passed；TeamWorkbench 定向 19 passed；前端生产构建通过。
- [x] 5.2 Harness/Backend Ruff、OpenSpec strict validation、HTML parser 和 git diff --check 均通过；原型无脚本，无需脚本语法检查。
- [x] 5.3 最终 diff 确认无 migration、无错误正文/凭据持久化、无自动重试、无对外代理端口；完整前端构建有现有 chunk-size 提示。
- [ ] 5.4 重建 API、Run Worker 和 Web 镜像后重新运行原始 28−9+6 团队任务，确认不再在模型请求前失败，并记录 503 诊断是否覆盖真实过载响应。
