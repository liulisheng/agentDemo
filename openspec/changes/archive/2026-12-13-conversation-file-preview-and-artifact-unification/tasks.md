# Tasks

## 1. 原型与中文说明

- [x] 1.1 更新 `docs/原型/员工对话文件工作区.html`：同一 WorkspaceFile/最新 Artifact 只显示一个主条目，Artifact-only 项放入折叠“历史交付版本”；READY 大尺寸预览 Modal 含长正文、独立滚动和关闭操作，并覆盖管理员/Viewer、空/加载/失败/扫描中/成功状态；使用 HTML parser 和 `node --check` 验证原型，不得包含真实 API 请求。
- [x] 1.2 更新 `docs/Conversation工作区与文件API.md` 和本 Change 设计映射：说明精确 artifact_id 去重、历史版本折叠、preview/download READY 权限和键盘/窄屏行为；验收字段与原型一致，不新增数据模型或 API。

## 2. 文件列表与预览实现

- [x] 2.1 将右侧两个并列/重复文件清单改为统一“会话文件”视图：按 WorkspaceFile.artifact_id 合并其最新 Artifact，未关联 Artifact 进入折叠历史区；保留工作区活动/删除、等待收集、扫描、失败和 READY 状态；补组件测试覆盖精确去重、历史版本、Artifact-only 文件、空/加载/错误、Viewer 只读和重试。
- [x] 2.2 将长文本 Artifact 预览移入大尺寸 Modal：正文独立纵向滚动、标题和关闭/下载操作可见、窄屏无横向溢出、Escape 关闭并恢复焦点；补组件测试覆盖 READY、SCANNING/FAILED 禁用、长内容、预览 API 错误重试和键盘关闭。

## 3. 集成验收

- [x] 3.1 对照原型在 1440px 与现有窄屏断点验收：同一文件只有一个主行、历史区可折叠、右栏和正文分别滚动、Viewer 没有变更控件、READY 文件可预览/下载；执行 `npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx --reporter=dot`、`npm run build`、`openspec validate conversation-file-preview-and-artifact-unification --strict` 和 `git diff --check`。

## 4. 文件交付刷新与消息下载

- [x] 4.1 Run 进入终态时刷新当前 Conversation 的工作区和 Artifact 查询；员工答复中 `[文件名](...)`/`[下载：文件名](...)` 下载引用仅解析到当前会话同名 READY Artifact ID 并呈现可点击按钮，缺失/非 READY 时不得请求 href；组件测试验证 Run 完成后查询重新加载、READY 下载按钮调用 Artifact ID、越权/未知 href 不发请求，生产构建通过。
- [x] 4.2 更新 Spec/Design/中文 API 说明记录完成刷新时机、下载 href 不可信及 READY 授权约束；执行 `openspec validate conversation-file-preview-and-artifact-unification --strict` 和 `git diff --check`。
