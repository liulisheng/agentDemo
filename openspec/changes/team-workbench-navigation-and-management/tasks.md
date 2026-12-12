# Tasks

## 1. 管理台导航与运行页面拆分

- [ ] 1.1 在 `App.tsx` 增加运行总览、数字员工对话、团队协作和团队管理路由，并为旧入口配置兼容跳转；新增路由测试覆盖模式保留和未知/无权限目标，执行 `cd frontend && npm test -- App.test.tsx`。
- [ ] 1.2 调整 `ManagementLayout` 主导航为运行区/管理区同级入口，将“数字员工”重命名为“数字员工管理”；更新组件测试验证选中态、窄屏导航和路由跳转，执行 `cd frontend && npm test -- ManagementLayout.test.tsx`。
- [ ] 1.3 将现有 `ConversationWorkbenchPage` 的单员工与团队模式拆到独立路由并复用既有组件；补充单聊/团队列表互不混入、只读、长消息独立滚动和窄屏列表滚动测试，执行 `cd frontend && npm test -- ConversationWorkbenchPage.test.tsx TeamWorkbench.test.tsx`。
- [ ] 1.4 将 `/enterprise/workbench` 实现为轻量运行方式入口，只展示数字员工对话/团队协作说明与导航，不依赖新 Run 聚合 API；补充路由测试，并在 `docs/运行与验证说明.md` 记录入口和验证方式。

## 2. 团队管理与团队配置页面

- [ ] 2.1 提取 Team 配置表单与数据加载逻辑供管理页复用；新增团队列表、版本详情和草稿编辑视图，使用现有 Team API，不新增数据表或接口；组件测试覆盖管理员与只读成员。
- [ ] 2.2 实现成员 Deployment/角色/能力、Harness/EngineProvider、ModelRoute/实际模型与配置位置说明、Router/Finalizer、并发、编排模式、审批与交付策略配置；测试默认/覆盖路由显示、缺失模型配置提示、配置来源链接、草稿保存、成员增删、发布依赖错误、并发修订冲突和已发布版本只读。
- [ ] 2.3 将团队协作页改为仅选择已发布 TeamVersion，并增加到团队管理的入口；回归确认计划、任务操作、Activity、Worker Pool、Artifact/Delivery 流程和只读边界保持不变。
- [ ] 2.4 扩展团队 turn 请求的可选 `plan_intent`；默认 `ROUTER_PROPOSE` 保持旧行为，`USER_PLAN_EXECUTE` 要求 Router 转 DAG 并校验，校验通过自动调度、失败不创建 TaskAttempt；覆盖幂等键、权限、校验失败和工具级审批测试。
- [ ] 2.5 更新 `docs/团队协作与运行工作台导航.md`，说明导航层级、Team/TeamVersion 状态、角色/权限、两种计划意图、长计划阅读、API 兼容、已验证项/未验证项及命令；执行 `cd frontend && npm test` 和 `cd frontend && npm run build`。

## 3. 原型与集成验收

- [ ] 3.1 更新 `docs/原型/团队协作工作台.html`，展示 Router 规划/确认与用户方案直接执行两种模式，并加入摘要+可滚动长计划详情；使用演示数据。
- [x] 3.2 创建 `docs/原型/运行工作台.html` 与 `docs/原型/团队管理.html`；使用演示数据并沿用现有管理台视觉。
- [ ] 3.3 对三份原型运行 HTML parser、内联脚本 `node --check` 和 `git diff --check`；逐项对照原型检查同级导航、团队版本、草稿编辑、长计划面板、独立滚动区和两种计划意图。
- [ ] 3.4 执行 `cd frontend && npm test`、`cd frontend && npm run build` 与 `python -m pytest backend/tests/test_team_api.py backend/tests/test_team_turns.py backend/tests/test_conversations.py -q`；记录通过项与未验证项。
