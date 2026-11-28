# 执行观测与 Trace

更新时间：2026-11-29
状态：Trace/Usage/RawPayload 与受控思考链契约已验证；真实 Provider reasoning 正文字段未验证

## 数据分层

~~~mermaid
flowchart TD
  Session --> Run
  Run --> Span[TraceSpan]
  Run --> Model[ModelCallRecord]
  Run --> Tool[ToolInvocationRecord]
  Run --> Usage[UsageLedger]
  Run --> Payload[RawPayloadRef]
~~~

普通 Trace 只保存状态、父子关系、摘要和引用；RawPayloadPolicy 关闭时不保存正文，打开时只返回加密对象引用、哈希、大小和保留信息。

## Span 类型

Session、Run、Context、Skill、Tool、Runtime、Model、Memory、Approval、Sandbox、Channel、Result。Span 通过 trace_id、parent_span_id、run_id 和 sequence 关联。

## 租户隔离

TraceRepository、UsageLedger 和 RawPayloadStore 的查询都以 platform_id + tenant_id 为索引；跨租户查询返回空或资源不存在，不泄露资源存在性。

验证命令：
~~~bash
cd backend
python -m pytest tests/test_usage_observability.py tests/test_raw_payload_policy.py tests/test_control_plane_service.py -q
~~~

## 受控思考链

思考链分为两层：主时间线的结构化阶段，以及独立加密对象中的脱敏正文。

- `debug_reasoning_policies` 保存租户级开关、保留天数、单 Run 上限和脱敏规则版本；策略在 Run 创建时固化。
- `run_debug_reasoning_payloads` 只保存 `platform_id + tenant_id + run_id` 范围的对象引用、哈希、大小、密钥版本、脱敏版本、状态和保留期限。
- 正文使用现有 `RawPayloadPolicy`/加密 ObjectStore；普通 Trace、Usage、Message 和审计 payload 不保存正文。
- 普通用户读取自己发起或参与 Conversation 的 `USER_SAFE`；owner/admin 读取当前租户有权 Run 的 `ADMIN_DEBUG`。
- 两种视图都过滤隐藏 Prompt、SecretRef、凭据、完整工具参数、完整工具返回和跨租户内容。

思考链状态为 `DISABLED`、`CAPTURING`、`AVAILABLE`、`TRUNCATED`、`UNAVAILABLE`、`EXPIRED`、`DELETED`。思考链捕获或清理失败不改变 Run、Task 和 Orchestration 的终态。

员工工作台只在用户点击“查看思考链”后读取正文，并在收起后停止轮询。删除和到期处理先撤销读取权限；若对象存储失败，分别保留 `DELETED`/`EXPIRED` 与 `object_ref` 供 Worker 重试。若慢速上传迟到，索引保持撤销状态、将新对象引用挂入清理队列并立即请求删除。Run 进入终态后超过 5 分钟仍为 `CAPTURING` 的索引由 compare-and-set 收敛为 `UNAVAILABLE`，不会覆盖已完成捕获，活动或等待审批 Run 不受影响。

API：

- `GET/PUT /api/v1/runtime-debug/reasoning-policy`
- `GET/DELETE /api/v1/runs/{run_id}/reasoning`
- `GET /api/v1/orchestrations/{orchestration_id}/reasoning`

验证命令：

~~~bash
cd backend
python -m pytest tests/test_reasoning_debug_domain.py tests/test_reasoning_debug_api.py tests/test_control_plane_service.py -q
~~~
