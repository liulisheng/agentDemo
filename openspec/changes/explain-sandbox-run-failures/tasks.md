# Tasks

## 1. Run 失败摘要

- [x] 1.1 在员工工作台把 `RunDetails.error_category` 映射为固定、脱敏的中文说明，并在 FAILED Run 主时间线渲染独立失败提示；`SANDBOX_PROVIDER_UNAVAILABLE` 必须明确任务尚未执行且不会退回 Worker 宿主机。验证：运行 `ConversationWorkbenchPage.test.tsx` 定向用例，失败 Run 即使 Trace spans 为空也可见原因和下一步。
- [x] 1.2 为 `SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED`、`ENGINE_CONFIGURATION_REQUIRED`、`SANDBOX_RUNTIME_EXECUTION_FAILED` 和未知/缺失类别覆盖可理解的说明及通用兜底；验证：定向 React 测试确认不展示未映射原始字符串、异常正文、凭据或宿主路径，`UNKNOWN` 保持“结果待对账”且不建议直接重试。
- [x] 1.3 验证 Run 详情加载/请求失败时仍保留通用失败说明，FAILED 且 Trace 为空时仍可展开“查看运行日志（0 条）”并看到无日志说明，Run 状态不是 FAILED 时不出现该提示，Conversation 授权边界沿用现有 API。验证：定向测试覆盖 pending/error、空 Trace 和非 FAILED 状态，并运行现有 Conversation 权限回归。

## 2. 原型、文档与集成验证

- [x] 2.1 创建独立静态原型 `docs/原型/员工对话失败反馈.html`，沿用 `docs/原型/员工对话执行进展.html` 与现有 React/CSS 的布局、状态色和窄屏断点；提供沙箱不可用、已知配置错误、未知错误、空 Trace、空日志展开、查询失败、无权访问和正常成功状态演示。验证：HTML parser、`node --check`、JSDOM 状态/键盘焦点语义测试和 1080px/740px CSS 响应式断点结构断言通过；浏览器安全策略拒绝 `file://` 原型人工视口检查，限制已记入 design.md。原型不连接服务、不包含凭据。
- [x] 2.2 更新中文运行排障说明，记录错误类别到用户提示/下一步映射、参与者权限边界和“不自动重试”规则；验证：每个显示文案与 React、原型和规格一致。
- [x] 2.3 完成前端测试、生产构建、OpenSpec strict 和差异检查。验证：`cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx && npm run build`（34 项测试通过，Vite 构建通过）、`openspec validate explain-sandbox-run-failures --strict`、`git diff --check` 全部通过。
