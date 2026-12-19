# Tasks

## 1. MySQL 队列查询与 API

- [x] 1.1 新增 V018 `runs` state/submitter/FIFO 覆盖索引与中文 COMMENT；MySQL integration 检查 `information_schema.STATISTICS` 字段顺序/COMMENT、已有 table/column comments 不变、`EXPLAIN` 使用索引，并验证 migration preflight/apply/回滚只增删索引。验证：MigrationPreflight 单测 39 passed；MySQL migration runner 集成 25 passed。
- [x] 1.2 为 `ExecutionRepository` 增加个人 QUEUED 单员工 Run cursor 查询，并实现 MySQL/InMemory 版本；查询限定 platform/tenant/user，排除 orchestration/task/parent Run，稳定排序 `(created_at,run_id)`。验证：队列 API 单测 3 passed，MySQL Conversation/Run queue integration 1 passed。
- [x] 1.3 新增 `GET /api/v1/runs/queued` 与摘要 DTO；复用 `POST /api/v1/runs/{run_id}/cancel`，不返回 Prompt/Snapshot/Result/Secret。验证：个人队列 API 测试覆盖身份缺失、FIFO 分页、本人/跨租户/同租户其他提交者隔离、team 排除、最小字段和取消刷新；既有 cancel contract 覆盖领取竞态/重复请求。
- [x] 1.4 新增中文说明 `docs/我的排队任务使用与接口说明.md`，写明角色、租户/用户边界、API、分页、状态/错误、团队队列边界和验证方法；相关 Backend tests 29 passed，MySQL queue integration 1 passed，文档引用和 `git diff --check` 通过。

## 2. 工作台 UI 与静态原型

- [x] 2.1 新增前端 queued-list/cancel API client 与 React Query hooks；`ConversationWorkbenchPage.test.tsx` 验证查询、空/错误重试、取消确认、成功刷新和竞态状态。
- [x] 2.2 按 `docs/原型/我的排队任务.html` 在员工工作台增加排队数入口、跨 Conversation 列表、取消确认、进行中/竞态反馈、加载/空/错误/无权状态；React 组件测试 37 passed，前端 build 通过。
- [x] 2.3 交付独立静态原型 `docs/原型/我的排队任务.html` 和原型—实现映射；只用演示数据、不请求真实服务。验证：HTML parser、内联脚本 `node --check`、主流程/权限/加载/空/错误/取消结果与窄屏静态检查通过。

## 3. 集成验收

- [x] 3.1 V018 disposable MySQL migration/information_schema/EXPLAIN/rollback 验证、Backend 队列 API/Repository 测试、Workbench React 37 tests/build、`openspec validate my-queued-runs --strict` 与 `git diff --check` 通过。
- [x] 3.2 MySQL queue integration 验证本人多 Conversation FIFO、同租户其他提交者和 TEAM Run 隔离、取消后不再被 Worker claim；本地 Compose 已先备份主库、应用 V018、重建并健康检查 Backend/Web/Workers，验证静态资源已包含队列与取消文案；命令及尚未做登录浏览器端到端操作的范围记入 `docs/验证记录.md`。
