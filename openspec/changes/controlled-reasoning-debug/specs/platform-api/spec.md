# platform-api Specification

## ADDED Requirements

### Requirement: Reasoning policy API is tenant scoped

系统 SHALL 提供租户范围的思考链策略读取和更新 API：

```text
GET /api/v1/runtime-debug/reasoning-policy
PUT /api/v1/runtime-debug/reasoning-policy
```

#### Scenario: Administrator updates policy

- **WHEN** 当前租户 owner/admin 提交合法的 enabled、retention_days、max_bytes 和 redaction_version
- **THEN** API 保存策略并返回加密状态；策略只影响后续新 Run

#### Scenario: Invalid policy is rejected

- **WHEN** retention_days 不在 1～30 天、max_bytes 超过平台上限或加密 ObjectStore 不可用
- **THEN** API 返回稳定错误码，不更新策略且不创建对象

#### Scenario: Member updates policy

- **WHEN** 普通成员调用策略更新 API
- **THEN** API 返回权限拒绝，不泄露策略存储细节

### Requirement: Run reasoning API enforces participation and admin scope

系统 SHALL 提供：

```text
GET /api/v1/runs/{run_id}/reasoning
DELETE /api/v1/runs/{run_id}/reasoning
GET /api/v1/orchestrations/{orchestration_id}/reasoning
```

#### Scenario: Participant reads user-safe chain

- **WHEN** Conversation 创建者或参与者读取自己有权 Run
- **THEN** API 返回 `USER_SAFE` 正文、状态、sequence、时间和脱敏元数据

#### Scenario: Tenant admin reads admin-debug chain

- **WHEN** 当前租户 owner/admin 读取有权 Run
- **THEN** API 返回 `ADMIN_DEBUG` 正文、来源引擎、脱敏版本、大小、截断和保留状态

#### Scenario: Cross-tenant or unauthorized read

- **WHEN** 用户读取其他租户、未参与 Conversation 或无权团队子 Run
- **THEN** API 返回 `RESOURCE_NOT_FOUND` 语义且不返回 object_ref、正文或存在性信息

#### Scenario: Administrator deletes reasoning

- **WHEN** owner/admin 删除有权 Run 的思考链
- **THEN** API 先阻断正文读取，再异步或幂等删除对象并返回 `DELETED` 或可重试状态

#### Scenario: Delete races with a pending capture upload

- **WHEN** owner/admin 在思考链仍为 `CAPTURING` 时删除，且 Runtime 随后完成对象上传
- **THEN** 索引保持 `DELETED`，迟到对象进入幂等删除或后台重试流程，不恢复正文读取

#### Scenario: Delete before a capture index exists

- **WHEN** owner/admin 删除尚未创建 `CAPTURING` 索引的 queued Run
- **THEN** API 持久化 `DELETED` 墓碑；之后的 Worker 不得重新启用该 Run 的思考链捕获

### Requirement: API does not expose storage bypass

系统 SHALL 不向浏览器返回可绕过授权的长期 ObjectStore URL、密钥引用或正文存储路径，并为正文响应设置 `Cache-Control: no-store`。

#### Scenario: Browser receives reasoning response

- **WHEN** 已授权用户成功读取思考链
- **THEN** 响应只包含展示级正文和受控元数据，日志和错误响应不包含 Prompt、凭据或完整工具 payload
