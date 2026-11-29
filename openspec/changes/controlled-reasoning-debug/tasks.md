# Tasks

## 1. OpenSpec、数据模型和迁移

- [x] 1.1 创建 `controlled-reasoning-debug` change 的 proposal/design/tasks/spec，并在评审后保持普通用户、管理员、租户隔离和原型路径一致。
- [x] 1.2 新建 `docs/migrations/V015__controlled_reasoning_debug.sql` 与 down migration，创建 `debug_reasoning_policies` 和 `run_debug_reasoning_payloads`；表、字段、索引和约束全部写中文 `COMMENT`。
- [x] 1.3 为策略表添加租户复合主键、1～30 天保留约束、大小上限约束和管理员更新字段；为 Run 索引添加 `run_id + payload_kind` 幂等唯一键及过期清理索引。
- [x] 1.4 使用 `information_schema.TABLES` 和 `information_schema.COLUMNS` 集成测试验证新增表和字段中文注释、索引和租户约束。

## 2. Runtime 捕获、脱敏和加密对象

- [x] 2.1 新增 `ReasoningPolicyService`，读取/更新租户策略并在 Run 创建时固化快照；策略关闭或 ObjectStore 未加密时拒绝启用。
- [x] 2.2 新增 `ReasoningCapture` 端口和实现，只接收 allowlist reasoning 事件，按 sequence 聚合并按 UTF-8 字节上限截断。
- [x] 2.3 新增 `ReasoningRedactor`，生成 `USER_SAFE` 和 `ADMIN_DEBUG` 展示数据；覆盖 Bearer、短隐藏指令、同次 Run 完整工具参数/返回及跨租户字段过滤回归测试。
- [x] 2.4 复用 `RawPayloadPolicy`/加密 ObjectStore 保存正文，新增 `ReasoningPayloadRepository` 幂等写入、CAS 状态更新、删除和过期清理；撤销与迟到上传竞争时不恢复读取且对象删除可重试，终态 Run 遗留 CAPTURING 可安全收敛，捕获故障不得改变 Run 终态。
- [x] 2.5 为 Fake、Harness 和 Codex Runtime 适配器补充 reasoning 事件归一化测试；没有正文的 Provider 必须返回 `UNAVAILABLE` 而不伪造内容。

## 3. API、权限和审计

- [x] 3.1 增加策略 GET/PUT API，验证 owner/admin 可以更新、普通成员只读、非法保留范围和未加密 ObjectStore 被拒绝。
- [x] 3.2 增加 Run reasoning GET/DELETE API，验证 Conversation participant 返回 `USER_SAFE`，owner/admin 返回 `ADMIN_DEBUG`；覆盖无索引 queued Run 的 `DELETED` 墓碑、无权和跨租户 `RESOURCE_NOT_FOUND`。
- [x] 3.3 增加 Orchestration reasoning 聚合 API，验证 Router、成员、Finalizer 子 Run 按角色和 Task 分离，正文读取仍逐 Run 授权。
- [x] 3.4 增加思考链读取、策略变更、删除和过期清理的元数据审计；验证审计不包含正文、Prompt、凭据和工具 payload。
- [x] 3.5 验证响应设置 `Cache-Control: no-store`，不返回长期 ObjectStore URL、SecretRef 或密钥版本以外的密钥内容。

## 4. 员工与团队工作台实现

- [x] 4.1 在 `ConversationWorkbenchPage` 将 Trace 阶段映射为主时间线可见事件，并把思考链查询和普通消息查询分离。
- [x] 4.2 在 `ConversationWorkbench` 增加普通用户“查看思考链”展开面板、管理员调试标识、状态提示和删除确认；未授权身份不渲染管理员操作，正文只在用户点击后读取，收起后停止轮询。
- [x] 4.3 在 `TeamWorkbench` 按 Router、成员和 Finalizer 子 Run 显示结构化阶段和思考链入口，避免跨 Task 混合正文。
- [x] 4.4 在 `client.ts` 增加策略、Run 和 Orchestration reasoning 类型及 API；使用服务端权限结果控制入口。
- [x] 4.5 覆盖加载、空、失败、截断、过期、引擎不支持、只读和跨租户状态，保持现有 `--wb-*` 令牌、三栏布局和 1100px/760px 断点。

## 5. 原型、中文文档和验收

- [x] 5.1 创建并维护 `docs/原型/思考链与管理员调试.html`，展示租户上下文、普通成员/管理员身份、员工对话/团队协作切换、结构化阶段、USER_SAFE 思考链、ADMIN_DEBUG 面板、策略设置、删除确认和所有关键状态。
- [x] 5.2 按原型逐项实现视觉/交互验收：字段文案、状态语义、按钮、弹框、时间线、权限入口、窄屏布局和错误反馈与原型一致；输出可观察差异清单并修复未记录差异。
- [x] 5.3 更新 `docs/思考链与管理员调试设计.md`、`docs/execution-observability.md`、`docs/conversations-and-channels.md` 和验证记录，说明 API、数据模型、权限、租户边界、迁移、回滚、已验证项和未验证项。
- [x] 5.4 运行 HTML parser、脚本语法检查、前端组件测试、后端 API/集成测试、MySQL `information_schema` 注释校验和 `git diff --check`。
