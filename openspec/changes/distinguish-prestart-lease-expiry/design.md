# 执行前租约过期提示设计

## 功能与边界

执行前 STARTING 租约过期时，基于服务端 runs.started_at 判定 Runtime 未启动，fencing 旧 Worker 后安全重新排队一次；第二次启动前过期则终止为启动失败。已开始的 UNKNOWN 仍需保留人工核对，不自动重放。

## 数据与 API

started_at 已在 runs 表存在，但当前 RunRecord/Run API 未向前端返回。扩展 RunRecord 安全元数据和现有 Run 响应字段；MySQL Repository 读取现有列，不新增 migration。前端将旧的 RUN_LEASE_EXPIRED_RESULT_UNKNOWN 且 started_at 为空显示为“任务未启动”；新的执行前租约过期正常自动恢复，不展示 UNKNOWN。第二次未启动过期显示 RUN_PRESTART_LEASE_TIMEOUT 启动失败。其他 UNKNOWN 保持通用结果待确认提示，不笼统指定 DolphinScheduler。

## 架构与流程

```mermaid
flowchart LR
  DB[(runs.started_at / error_code)] --> API[授权 Run 摘要]
  API --> UI[对话状态提示]
  UI --> A{启动时间为空且租约过期?}
  A -->|是| PRE[任务未启动，不提示远端对账]
  A -->|否| POST[结果待确认，按需只读核查远端]
```

```mermaid
sequenceDiagram
  participant W as Worker
  participant D as MySQL
  participant A as Run API
  participant U as 对话 UI
  W->>D: STARTING 租约过期，started_at 仍为空
  D->>D: 收敛为 UNKNOWN/RUN_LEASE_EXPIRED_RESULT_UNKNOWN
  U->>A: 读取 Run 状态
  A-->>U: status、error_category、started_at
  U->>U: 显示“任务未启动”
```

## 权限、异常与回滚

沿用既有 Run 授权，不增加敏感字段；started_at 为执行生命周期时间，不含提示词或凭据。缺失错误类别或字段时维持通用 UNKNOWN 提示，不能推断未执行。回滚 UI 可隐藏分类提示；API 附加字段可向后兼容保留。

## 原型与验证

更新 docs/原型/员工对话失败反馈.html，增加租约过期前未启动与执行后结果未知两个独立演示状态，复用原有视觉令牌。

验证命令：

```bash
(cd frontend && npm run build)
openspec validate distinguish-prestart-lease-expiry --strict
git diff --check
```
