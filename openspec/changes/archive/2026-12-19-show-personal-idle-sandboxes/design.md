# 个人空闲沙箱可见性设计

## 功能与边界

已登录用户在“我的任务”查看本人保留的空闲沙箱、最近使用对话和预计到期时间。任务排队时如个人额度已满且无法复用，显示原因。团队编排仍由团队协作管理。

## 架构与流程

```mermaid
flowchart LR
  P[我的任务] --> A[个人沙箱摘要 API]
  A --> I[认证上下文]
  A --> R[(runs / sandbox_instances / audit_events)]
  P --> Q[个人活动任务 API]
```

```mermaid
sequenceDiagram
  participant P as 我的任务
  participant A as 摘要 API
  participant D as MySQL
  P->>A: 查询本人沙箱及等待原因
  A->>D: 按平台、租户、本人过滤
  D-->>A: 空闲实例、最近使用记录、排队快照
  A-->>P: 安全摘要和到期时间
  Note over P: 每 10 秒刷新；到期后以回收状态为准
```

## 数据模型与 API

沿用 sandbox_instances 的 owner_user_hash、status、scope_type、idle_expires_at 和 scope_key_hash；用审计的实例关联 Run 获取最近使用的对话。仅返回本人授权的对话标题和标识，缺失时显示来源未知。空闲时 current_run_id 为空，不能据此判断来源。

`GET /api/v1/runs/sandbox-usage` 返回本人空闲项及排队原因摘要；`POST /api/v1/runs/sandboxes/{id}/stop` 停止本人 IDLE 实例。空闲项包含实例标识、状态、到期时间、复用范围、最近使用对话；等待项按 run_id 包含个人额度占用数、上限及最近空闲到期时间。复用范围和策略指纹匹配时不标为个人额度阻塞。额度计数与现有调度规则一致，使用快照上限；信息不足不推断原因。到期时间不承诺任务启动时间。

## 权限与异常

平台、租户来自认证上下文；用租户和用户计算 owner hash。对话信息额外检查参与权限。响应不包含 Provider 引用、凭据、scope hash 或正文。读取失败单独提示并允许重试；刷新发现状态变化时移除旧项。接口只读，不触发回收；回收仍由 Worker 负责。

本人主动停止时，在数据库事务中锁定并核验 IDLE 和 owner，递增 fencing token 后改为 STOPPING，并保留短期回收租约避免后台清理器并发操作；再由 Provider stop、inspect、destroy。只有确认销毁后 mark_stopped 才释放额度。并发复用先赢时拒绝停止；停止失败保留 STOPPING 并交给现有回收器重试。任务列表将 TRUSTED_WORKER 标为等待 Worker，沙箱额度原因仅显示在能够确认被个人额度阻塞的 Run 上。

## 迁移与回滚

无表结构变更。回滚页面和 API 可恢复原行为；不影响现有实例。审计缺失时保留空闲状态并显示来源未知。

## 原型与验证

原型：`docs/原型/个人空闲沙箱与排队原因.html`，映射至 MyTasksPage 的空闲沙箱区和排队提示。

已核对现有配额 SQL、审计关联和空闲回收路径。后端测试覆盖用户/租户额度、复用、到期回收、owner 拒绝和 Provider 失败保留额度；MySQL 测试覆盖空闲实例、可复用/不可复用等待判定和用户隔离。前端测试覆盖本人摘要、Worker/沙箱等待区分、键盘停止确认及失败反馈。真实 Docker/Kubernetes Provider 销毁仍未端到端验证。

```bash
(cd frontend && npm run build)
openspec validate show-personal-idle-sandboxes --strict
git diff --check
```
