# Tasks

## 1. 工作区策略与持久化

- [x] 1.1 核对现有 WorkspaceProfile、Session 和 Runtime environment schema；确定最小字段增量，列明每个字段含义、租户归属、约束/索引、迁移顺序和回滚边界，完成设计文档数据模型表复核。
- [x] 1.2 在 `docs/migrations/` 新增向前迁移和回滚脚本；所有新增/变更表列有中文 COMMENT，执行 MySQL 集成校验并通过 `information_schema.TABLES`、`information_schema.COLUMNS` 断言表及字段注释。
- [x] 1.3 实现 Conversation Workspace 生命周期、租约、配额与租户/Conversation 授权；运行 `backend` 工作区测试并观察跨租户、错租约、超配额、未授权删除、7 天恢复期限和 Worker fencing 请求均符合规格。
- [x] 1.4 为 Workspace API 和业务模型增加中文用途文档及状态说明；执行 `openspec validate single-agent-conversation-file-workspace --strict`。

## 2. Harness 文件操作边界

- [x] 2.1 核对并记录 DeepSeek Harness 锁定 SDK 的文件工具边界；实现受控 MCP 文件读写工具并用路径契约测试证明相对路径限制、删除开关、绝对路径/目录穿越/symlink/特殊文件拒绝，验证默认未开放终端。
- [x] 2.2 将固定 WorkspaceRef 和文件操作 allowlist 接入 RuntimeRequest/RunSnapshot；执行后端 Runtime/Resolver 测试，验证旧 Session 不获得新增能力且新 Run 使用精确 WorkspaceProfile 版本。
- [x] 2.3 实现持久化 Workspace Provider 和运行容器挂载；通过 Worker 集成验证不同租户/Conversation 的工作区不能互相挂载、同 Conversation 后续 Run 可恢复内容、租约过期后旧 fencing token 不能写回。
- [x] 2.4 为创建、挂载、路径拒绝、用户明确指令触发的工作区内删除/恢复、释放和配额错误补齐中文注释、Trace 摘要及错误文档；验证日志不包含文件正文、Secret、绝对路径或原始 object_ref。

## 3. Artifact 收集与单员工 API

- [x] 3.1 实现按 Run 前后文件清单差异收集 Artifact；新增、修改、无变更、取消和部分失败用例均通过 Artifact Collector 定向测试，重复收集以相同摘要得到同一 Artifact。
- [x] 3.2 将文件内容经 ObjectStore 保存并复用 MediaAsset/ExecutionArtifact；MySQL 集成验证来源 Run、租户复合键、SHA-256、版本关系和 SCANNING/READY/FAILED 状态。
- [x] 3.3 新增 Conversation Workspace 文件列表与 Artifact 分页/状态 API，复用受控预览/下载 API；API 集成测试验证参与者权限、Viewer 只读、跨租户拒绝、扫描前禁止下载和错误重试语义。
- [x] 3.4 更新中文对象存储、Artifact、API/状态文档和 OpenSpec 规格；执行对应 Artifact/Conversation 后端测试与 `openspec validate single-agent-conversation-file-workspace --strict`。

## 4. 工作台与原型验收

- [x] 4.1 创建 `docs/原型/员工对话文件工作区.html`，覆盖 Deployment 文件策略配置、会话文件列表、Run 快照、租户上下文、成员只读、明确指令删除/恢复、空/加载/错误/扫描中/成功和长列表独立滚动状态；运行 HTML parser、`node --check` 和 `git diff --check`。
- [x] 4.2 按原型实现 Deployment 会话文件工作区配置入口和单员工 Conversation 文件面板；组件测试核对管理员编辑/发布、成员只读、新配置只影响新 Session、文件状态、字段文案和窄屏布局。
- [x] 4.3 前端组件测试覆盖管理员/成员、策略验证拒绝、文件新增/编辑/明确删除/恢复与重名冲突、不可变 Artifact、扫描等待、空、加载、错误、长列表滚动、跨租户切换和查询重试；执行 `frontend` 定向测试与生产构建。
- [x] 4.4 同步中文用户说明与验收步骤；实际 UI 对照原型验证 1440px 桌面和现有窄屏断点、键盘操作、工作区隔离提示和 READY 文件预览/下载。

## 5. 端到端集成

- [x] 5.1 完成 Fake/DeepSeek Worker 到 Workspace、Artifact、Conversation UI 的端到端验收；验证文件创建、后续 Run 编辑、Artifact 不可变版本、扫描失败反馈、取消与租约清理。
- [x] 5.2 在 disposable MySQL 环境验证新 migration 正向、信息架构中文注释、租户隔离、应用重启恢复和回滚；保留所有既有 Artifact，不删除历史数据。
- [x] 5.3 执行 `openspec validate single-agent-conversation-file-workspace --strict`、各层定向测试、HTML parser、脚本语法检查和 `git diff --check`，汇总已验证项、未验证项与部署回滚步骤。
