# Tasks

## 1. MySQL 队列查询与 API

- [ ] 1.1 新增 V018 `runs` submitter/state/FIFO 覆盖索引与中文 COMMENT；MySQL integration 检查 `information_schema.STATISTICS` 字段顺序/COMMENT、已有 table/column comments 不变、`EXPLAIN` 使用索引，并验证 migration preflight/apply/回滚只增删索引。
- [ ] 1.2 为 `ExecutionRepository` 增加个人 QUEUED 单员工 Run cursor 查询，并实现 MySQL/InMemory 版本；查询限定 platform/tenant/user，排除 orchestration/task/parent Run，稳定排序 `(created_at,run_id)`。验证：`tests/test_my_queued_runs.py` 覆盖本人/跨用户/跨租户、团队 Run 排除、空 submitter、同秒 cursor 和页边界。
- [ ] 1.3 新增 `GET /api/v1/runs/queued` 与摘要 DTO；复用 `POST /api/v1/runs/{run_id}/cancel`，不返回 Prompt/Snapshot/Result/Secret。验证 API tests 覆盖身份缺失、本人列表、他人不可见、最小字段和取消 race/重复请求。
- [ ] 1.4 新增中文说明 `docs/我的排队任务使用与接口说明.md`，写明角色、租户/用户边界、API、分页、状态/错误、团队队列边界和验证方法；相关 Backend 测试与文档命令通过。

## 2. 工作台 UI 与静态原型

- [ ] 2.1 新增前端 queued-list/cancel API client 与 React Query hooks；测试覆盖轮询刷新、重试、成功失效缓存和取消返回 CANCELLING 时保留状态。
- [ ] 2.2 按 `docs/原型/我的排队任务.html` 在员工工作台增加排队数入口、跨 Conversation 列表、取消确认、进行中/竞态反馈、加载/空/错误/无权状态；React 组件测试验证字段、文案、按钮和状态与原型一致，键盘/窄屏可操作。
- [ ] 2.3 交付独立静态原型 `docs/原型/我的排队任务.html` 和原型—实现映射；只用演示数据、不请求真实服务。验证：HTML parser、内联脚本 `node --check`、主流程/权限/加载/空/错误/取消结果与窄屏静态检查通过。

## 3. 集成验收

- [ ] 3.1 MySQL migration/信息架构校验、Backend API/Repository 测试、Workbench React tests/build、`openspec validate my-queued-runs --strict` 与 `git diff --check` 全部通过。
- [ ] 3.2 本地验收本人多 Conversation FIFO 列表、无权用户隔离、队列取消后 Run 不再被 Worker 领取、Worker 已领取时显示 CANCELLING；更新 `docs/验证记录.md` 记录命令和观测结果。
