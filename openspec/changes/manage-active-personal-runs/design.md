# 个人任务运行与停止设计

## Context

现有个人队列仅查询 QUEUED。取消接口已校验提交者并支持 STARTING/RUNNING → CANCELLING。Worker 通过 Runtime.cancel 停止执行；沙箱执行器先关闭模型出站租约，再停止实例。实例销毁由租约释放逻辑处理，现有复用策略可能保留空闲实例，不能把停止等同于销毁。

## 功能与边界

已登录员工对话用户可在“我的任务”中跨对话查看本人提交的单员工活动任务，打开关联对话或停止指定 Run。仅显示安全摘要；团队任务由团队入口管理，管理员跨用户操作不在本期。

## 架构

```mermaid
flowchart LR
  UI[员工工作台] --> A[个人活动查询与取消 API]
  A --> R[认证身份与 Run 仓储]
  R --> DB[(MySQL runs / 审计)]
  W[持租约 Worker] --> DB
  W --> E[Runtime 停止与出站撤权]
  E --> P[沙箱 Provider]
  W --> C[租约释放与销毁]
  C --> DB
```

## 停止流程

```mermaid
sequenceDiagram
  participant U as 用户
  participant A as API
  participant D as 数据库
  participant W as Worker
  participant P as 沙箱 Provider
  U->>A: 确认停止指定 Run
  A->>D: 锁行校验身份及状态
  D-->>A: CANCELLING
  W->>D: 续租时发现取消
  W->>P: 撤销出站并停止实例
  alt 确认停止
    W->>P: 释放租约并销毁本次实例
    W->>D: 记录执行终态与清理结果
  else 无法确认
    W->>D: 围栏为 UNKNOWN 并记录待对账
  end
  U->>A: 查询最新状态
```

## 数据模型与 API

- 沿用 runs 的平台、租户、提交者、状态、创建时间、租约及围栏字段；关联 sessions、员工和对话摘要。过滤团队关联与 TEAM 对话。沿用现有审计记录关联 run_id，记录清理阶段及稳定错误类别；须保证清理意图和结果可持久恢复，不能仅依赖进程内状态。
- `GET /api/v1/runs/active?group=running|queued&limit=20&cursor=...`：返回 items、next_cursor、total；每项包含 run_id、status、session_id、employee_id、employee_name、conversation_id、conversation_title、created_at、started_at（可空）、cleanup_status。运行与排队分别查询，按创建时间及 run_id 稳定分页，游标包含排序位置；总数和查询使用相同过滤条件。原 queued API 保持兼容。
- `POST /api/v1/runs/{run_id}/cancel`：复用现有接口。QUEUED → CANCELLED；STARTING/RUNNING → CANCELLING；终态或重复请求返回最新状态。
- `GET /api/v1/runs/{run_id}/activity`：仅本人单员工任务的安全状态摘要，供任务离开活动列表后继续查询停止和清理结果。cleanup_status 规划为 NOT_REQUIRED、PENDING、COMPLETED、FAILED、UNKNOWN；不将非隔离执行显示为沙箱已销毁。
- AWAITING_APPROVAL 不占运行列表，沿用对话审批入口；UNKNOWN 的停止请求通过状态查询保留反馈。活动查询只列 QUEUED、STARTING、RUNNING、CANCELLING。
- 无新增业务表或字段。先评估现有索引及 EXPLAIN；必要时新增向前索引 migration，不修改 V018。若需变更表字段，补充中文表列 COMMENT、索引和回滚并通过 information_schema 验证。

## 权限、状态与交互

在“运行”导航下，个人任务与数字员工对话、团队协作同级，路由为 /enterprise/my-tasks。员工对话原“排队任务”按钮改为跳转该页，移除原弹层和重复查询。查看对话时携带员工及对话标识，工作台按当前身份重新读取授权数据。团队任务继续在团队协作管理。

- 认证上下文限定 platform、tenant、submitter；查询与状态接口排除团队任务。取消接口事务内复核提交者；跨租户统一未找到。前端按钮不是授权依据。摘要不含正文、路径、Worker 标识、凭据和 Provider 引用。
- 独立的“我的任务”页面先显示运行中，再显示排队中；运行中包含启动中、运行中、正在停止。显示员工、对话、提交时间和可用的开始时间。历史无对话绑定时显示 Session，不提供无效跳转。
- 排队项保留“取消排队”；运行项提供“停止执行”，确认框说明会停止本次运行并回收其沙箱，已产生的外部副作用不会自动撤销。正在停止时禁用按钮。完成后刷新对话并显示结果；清理未完成时保留状态提示及查询入口。
- 页面打开时每 10 秒刷新，窗口恢复及操作后刷新；请求失败保留上次数据并标注未更新，提供重试。租户切换清空缓存与选中项。使用现有浅色面板、状态色及 740px 断点。
- 原型：`docs/原型/我的任务运行与停止.html`；映射至独立的个人任务页面、ManagementLayout、ConversationWorkbench 和 API client。

## 异常、重试与审计

- 仅持有对应租约和围栏令牌的 Worker 操作该 Run 实例。取消时强制销毁本次隔离实例，覆盖空闲复用策略；不可停止其他实例或共享工作区。工作区内容按既有持久化策略保留。
- 在调用 Provider 前持久化关联 Run、实例和围栏版本的清理意图，完成后追加结果事件；后台扫描未完成意图并核对租约再重试。实施时确认现有审计存储支持可靠写入和按租户、Run 查询；若不支持，先补充持久记录方案及迁移，不能仅靠日志恢复。
- Worker 确认停止后才写 CANCELLED；停止超时、租约丢失或结果不确定写 UNKNOWN。清理失败单独标记 FAILED/UNKNOWN，不伪造销毁成功；持久化清理意图由回收任务按实例标识与租约围栏重试，避免误删已重新分配实例。清理完成以 Provider 确认及审计为准。
- 取消与正常完成竞争时返回数据库最终状态；重复请求不重复执行。记录请求者、Run、时间、状态变化和清理结果，Trace/日志仅包含脱敏类别；对账超时提示人工处理。

## 迁移与回滚

先部署兼容状态查询及清理记录，再启用 Worker 停止清理，最后开放前端入口。回滚前端可恢复排队入口；回滚 Worker 前须处理正在取消和待清理实例，保留审计记录。新增索引如有需要通过独立向前迁移及对应回滚脚本管理。

## 验证

已核对现有取消事务、Worker 取消监控、沙箱停止和释放路径。独立页面目前显示提交时间；开始时间和清理状态查询按后续任务补齐。尚未实施或验证真实 Provider 的取消与销毁、竞态、页面和数据库查询性能。

验证命令（实施时执行）：

```bash
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx)
(cd frontend && npm run build)
openspec validate manage-active-personal-runs --strict
git diff --check
```

后端补充活动查询、取消竞态、租约围栏、清理重试和租户隔离测试；真实 Provider 验收需确认实例消失、出站关闭、额度释放及审计关联。
