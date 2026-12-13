# Design

## Context

现有系统已有 WorkspaceProfile、SandboxProfile、opaque `WorkspaceRef`、ObjectStore、Conversation 级 ExecutionArtifact 和通用 Artifact 预览/下载能力。普通单员工 Run 尚未把 Workspace/Sandbox 交给 Harness；Harness 文件系统工具默认关闭；现有 Artifact 列表主要从 Orchestration 查询，尚无单员工 Conversation 工作区文件列表和收集流程。动机与范围见 [proposal.md](proposal.md)，外部行为见本 Change 的三个 spec delta。

原型与实现映射基线为 [员工对话文件工作区](../../../docs/原型/员工对话文件工作区.html)：中栏保留消息时间线和输入区，新增“会话文件”面板；右栏保留 Run 快照并显示 WorkspaceProfile、保留策略和权限摘要；文件面板的列表、扫描、失败、权限只读与下载状态映射到本设计 API/state。

## Goals / Non-Goals

**Goals:**

- 用户可通过自然语言让员工在当前 Conversation 工作区创建、读取和编辑文件，并在后续 Run 继续引用保留文件。
- 文件只在租户/Conversation 授权工作区内操作，宿主路径永不进入模型上下文、浏览器或公开 API。
- Run 新增/修改文件成为不可变 Artifact，使用现有 ObjectStore 与 Artifact 权限、扫描、预览和下载流程。
- 文件操作、拒绝、Artifact 收集状态可从 Run Trace 和工作台追踪。

**Non-Goals:**

- 本期不开放通用终端、任意命令执行、Git 仓库修改、浏览器控制、团队共享工作区或外部 IM。
- 本期不提供 Web IDE 式手工编辑器；编辑通过对话指令完成，面板用于查看文件和 Run 产物。
- 本期不允许模型删除 Artifact、跨 Conversation 复制文件或改变工作区权限。

## 功能设计

### 策略配置入口

配置入口位于 **数字员工管理 → 该员工的 Deployment → 运行配置 → 会话文件工作区**，保存主体为当前租户管理员。WorkspaceProfile 是租户本地配置，不放进可跨租户发布的 EmployeeVersion；Deployment 固定 WorkspaceProfile ID/版本，避免发布方替接收租户配置文件目录或保留策略。普通成员只读查看有效策略和本次 Run 快照。

首期表单字段：

| 配置项 | 允许值/默认值 | 说明 |
|---|---|---|
| 文件工作区 | 关闭（默认）/启用 | Worker 尚未支持时禁用启用开关 |
| 文件操作 | 读取、创建、编辑；删除为独立关闭的可选权限；永远禁止目录外访问 | Harness 工具只在虚拟工作区根路径生效 |
| 文件类型 | `.txt`、`.md`、`.csv`、`.json`（可选）；其他默认拒绝 | 同时按内容嗅探 MIME，扩展名不作为唯一校验 |
| 单文件上限 | 默认 10 MiB，租户策略上限以内 | 大小由服务端和工作区双重限制 |
| 工作区上限 | 默认 100 MiB / 100 个文件 | 保存前验证不超过 Sandbox/租户配额 |
| 保留范围 | 当前 Session / 当前 Conversation；Conversation 为推荐默认 | 配置后只对新 Conversation/Session 生效 |
| 工作区内创建/编辑 | 由管理员显式授权后，员工可直接在当前隔离工作区操作 | 逐次自然语言请求限定本次操作，不授权外部写入 |
| 删除当前工作区文件 | 独立开关，默认关闭；员工仅响应用户在当前 Run 中明确指定文件的删除指令 | 只能删除当前 Conversation 工作区普通文件；采用 7 天可恢复删除区，不作用于 Artifact |
| 网络/终端 | 无网络、关闭终端 | 不是用户可放宽的文件工作区字段；由平台策略固定 |

管理员保存后，Deployment 新修订固定以上策略摘要。配置页显示“只影响新会话”；现有会话维持原策略，可由管理员结束后再清理，不在运行中热切换挂载。

### 用户可见流程

1. 管理员为 Deployment 选择已发布的文件工作区策略，包括是否启用文件、SESSION/CONVERSATION 保留、目录配额、扩展名/MIME/大小限制和网络策略。默认不启用。
2. 用户创建新 Conversation/Session；平台解析并固定运行配置和 WorkspaceProfile 精确版本。未启用工作区时，员工不得暗示已创建文件。
3. 用户上传已有文件时，文件先进入平台 ObjectStore，再以经授权的 RuntimeAttachmentRef 复制到 Conversation 工作区。禁止从浏览器传宿主路径。
4. Run Worker 领取任务后获得租户、Conversation、Session、Run 固定的 opaque WorkspaceRef；DeepSeek Harness 只开放工作区限定文件 API，禁用终端、工作目录切换、任意宿主挂载和未授权网络。删除仅在用户本轮明确指定文件时由 Workspace Tool 移入当前工作区删除区；不推断或扩展删除目标。
5. Worker 在执行前后获取文件清单差异。新增或修改的普通文件先进入 ObjectStore，再创建扫描中的 Artifact；扫描成功后为 READY，工作台显示文件名、大小、版本、来源 Run、预览/下载状态。
6. 后续同 Conversation Run 可读取已授权文件。再次编辑时生成新的 Artifact 版本，不改写已下载或已交付内容。删除只在当前工作区新增 tombstone，内容在隔离的删除区保留 7 天；期间可通过用户明确指令恢复，过期后由清理流程回收。历史 Artifact、已交付版本和其他 Conversation 文件保持不变。

### 架构图

```mermaid
flowchart LR
  U[用户 / Conversation] --> API[控制面 API]
  API --> S[Session / RunSnapshot]
  S --> W[WorkspaceProvider]
  W --> SB[隔离 Workspace + Sandbox]
  SB --> H[DeepSeek Harness 文件工具]
  H --> FS[会话文件系统]
  FS --> C[Artifact Collector]
  C --> SC[扫描 / 类型校验]
  SC --> O[ObjectStore]
  O --> A[MediaAsset + ExecutionArtifact]
  A --> UI[单员工工作台文件面板]
```

### Run 时序

```mermaid
sequenceDiagram
  participant UI as 工作台
  participant API as 控制面
  participant W as Run Worker
  participant WP as WorkspaceProvider
  participant H as DeepSeek Harness
  participant C as Artifact Collector
  participant O as ObjectStore
  UI->>API: 提交消息 + 幂等键
  API->>API: 保存 USER Message、固定 RunSnapshot、入队 Run
  W->>WP: 按租户/Conversation/Session 恢复工作区租约
  WP-->>W: opaque WorkspaceRef + 文件清单摘要
  W->>H: prompt + 受限 workspace + 禁用终端策略
  H->>H: 在允许目录创建/读取/编辑文件
  H-->>W: 结果和工具事件
  W->>C: workspace_ref + 前后 manifest + Run 来源
  C->>O: 受控复制文件、计算 SHA-256、创建 MediaAsset
  C->>API: 创建幂等 Artifact，状态 SCANNING
  API-->>UI: 文件与 Artifact 状态
  O-->>C: 扫描完成
  C->>API: Artifact READY / FAILED
  UI->>API: 查询 Conversation 文件和 Artifact
  API-->>UI: 授权后的文件清单与状态
```

## Decisions

### 1. 使用平台工作区作为执行副本，ObjectStore 作为交付权威来源

Harness 私有 Session/Home 不能作为唯一文件来源。平台 ObjectStore 继续作为上传文件和交付产物的权威内容仓储；工作区只保存供连续 Run 使用的可变副本。每个完成 Run 的文件快照独立登记为 Artifact。

替代方案：只依赖 Harness Session Home 的文件。拒绝原因：缺少平台级租户授权、Artifact 扫描、下载权限和跨 Worker 恢复边界。

### 2. 工作区按 Conversation 绑定并由 Run lease 使用

控制面保存 Conversation 对应的 opaque workspace identity、固定 Profile 版本、保留策略和租约状态；Worker 每次 Run 获取短期租约后挂载。PERSISTENT 内容跨同 Conversation Run 保留；EPHEMERAL 内容在收集 Artifact 后释放。不得把一个 Session 的 opaque ref直接信任为授权证明，每次挂载都重新校验 platform、tenant、conversation、profile 和 lease。

替代方案：每 Run 新建工作区。拒绝原因：无法满足对话式持续编辑/追问；后续可为 EPHEMERAL 策略保留此选项。

### 3. 使用受控 MCP 文件工具，不把 Harness 的 `cwd` 当安全边界

DeepSeek Harness 官方 `dsh-fs-local` 文档说明 `cwd` 只是相对路径解析默认值，绝对路径和 `..` 可以逃逸；`dsh-fs-sandbox` 的 workspace-write 模式约束 mutation，不为普通读取建立根目录隔离，而且 Harness 仍共享宿主内核。项目锁定 SDK 的全路径访问控制契约尚未证明，因此本 Change 使用 Python MCP 文件工具代理：输入只接受相对路径，服务端统一规范化、逐段检查并拒绝 symlink/特殊文件，然后在固定 opaque WorkspaceRef 根下操作；模型不接收真实路径。Harness 内置 `tool-fs`、工作目录切换和终端保持禁用，Run 只获得精确固定版本的受控文件工具。

替代方案：启用 SDK 内置 `tool-fs` 并设置工作目录。拒绝原因：工作目录不是路径约束；只有获得锁定 SDK 对绝对路径、父目录和符号链接拒绝的契约证据后才能改用原生文件工具。

### 4. Artifact 是不可变文件版本

Collector 以 `(tenant_id, conversation_id, run_id, normalized_path, sha256)` 建立幂等键。修改文件形成新 Artifact，旧 Artifact 保留；路径只作为显示和工作区定位字段，ObjectStore object_ref 由平台生成。忽略临时文件、软/硬链接、socket、设备文件和策略拒绝类型。扫描成功前禁止预览/下载。

替代方案：Artifact 指向工作区中的活动文件。拒绝原因：文件后续被改写会导致历史交付内容漂移。

### 5. Artifact Collector 与 Run 成功状态分离但可观测

Run 的文本答复与文件收集分别记录状态。只在 Artifact READY 后展示可下载入口；收集失败时保留已经成功的其他 Artifact 和文本答复，并显示明确的“文件同步失败”及幂等重试入口。Run 取消时只收集策略明确允许的完整文件，不收集临时/半写入文件。

## 数据模型

复用 `workspace_profiles`、`sessions.workspace_ref/runtime_workspace_ref`、`media_assets`、`execution_artifacts` 和 ObjectStore，不重复存储文件正文。V001 已有 Session workspace_ref，V003 已有 runtime_workspace_ref，V009 已把 WorkspaceProfile 绑定列迁至 Deployment runtime config，但 EngineProvider 明确拒绝使用这些字段，因此本 Change 需接通 Worker 生命周期。新增 `conversation_workspaces` 作为一个单员工 Conversation 的持久绑定：

| 字段 | 含义/边界 |
|---|---|
| `platform_id`, `tenant_id` | 复合租户归属键；所有查询必须同时匹配 |
| `conversation_id` | 唯一绑定的单员工 Conversation；复合外键同租户 |
| `workspace_id` | 平台生成的工作区标识，不暴露宿主路径 |
| `workspace_profile_id`, `workspace_profile_version` | 精确策略版本 |
| `mode`, `retention_policy` | NO_FILES/EPHEMERAL/PERSISTENT 与 SESSION/CONVERSATION |
| `storage_ref` | 加密/opaque Provider 引用，禁止保存本机绝对路径 |
| `manifest_sha256`, `manifest_revision` | 当前文件清单摘要与乐观并发版本 |
| `deleted_at`, `delete_expires_at`（文件清单项） | 软删除时间和 7 天恢复截止时间；已删除内容对正常 Harness 文件工具隐藏 |
| `quota_bytes`, `quota_files`, `used_bytes` | 配额与用量，不得超过已发布策略上限 |
| `status`, `lease_expires_at`, `expires_at` | INIT/READY/LEASED/FAILED/DELETING/DELETED 生命周期 |
| `created_at`, `updated_at` | 服务端时间 |

新增 `conversation_workspace_files` 作为文件 manifest 元数据：

| 字段 | 含义/边界 |
|---|---|
| `platform_id`, `tenant_id`, `workspace_id` | 复合租户归属键，关联一个 Conversation Workspace |
| `file_id` | 平台生成的文件清单行标识 |
| `relative_path` | NFC 规范化相对路径；唯一键只允许同一工作区一份活动文件 |
| `active_path_sha256` | 活动文件的规范相对路径 SHA-256；非 ACTIVE 状态为 NULL，避免 MySQL 长 UTF-8 路径唯一索引限制 |
| `mime_type`, `size_bytes`, `content_sha256` | 最近已收集版本的内容摘要；正文不存 MySQL |
| `artifact_id` | 已收集的不可变 Artifact；可空表示用户上传/未收集工作区副本 |
| `file_state` | ACTIVE、TOMBSTONED、GC_PENDING、DELETED |
| `deleted_at`, `delete_expires_at` | 删除时间和 7 天恢复截止时间；已删除内容对 Harness 工具隐藏 |
| `created_at`, `updated_at` | 服务端时间 |

两表使用 `(platform_id, tenant_id)` 复合外键关联 tenant；workspace 以 `(platform_id, tenant_id, workspace_id)` 复合键引用，并通过复合外键关联精确 WorkspaceProfile 版本与 Conversation。manifest revision 使用乐观并发；文件项的 `active_path_sha256` 仅对 ACTIVE 行赋值，唯一索引 `(platform_id, tenant_id, workspace_id, active_path_sha256)` 防止相同活动路径，同时允许保留历史和 tombstone。Artifact 继续使用既有表，`artifact_id` 不让客户端写入。

Artifact 文件索引复用既有 `execution_artifacts`，由 `conversation_workspace_files.artifact_id` 关联工作区活动版本；路径、版本和 tombstone 只在文件清单表管理，无需改写 Artifact 主表。文件正文仍在 MediaAsset/ObjectStore。任何新增/变更表和字段都要有中文 COMMENT；使用新 forward migration，down migration 仅删除本 Change 新建对象或恢复可逆元数据。不得改写已应用 migration。

## API 与状态

已实现的 Conversation 查询接口：

- `GET /api/v1/conversations/{conversation_id}/workspace`：返回权限过滤后的 Profile 摘要、保留策略、配额和工作区状态，不返回宿主路径或原始 workspace_ref。
- `GET /api/v1/conversations/{conversation_id}/workspace/files?include_deleted=false`：返回相对路径、媒体类型、大小、摘要、最后变更 Run、Artifact 和 tombstone 到期状态；路径按 POSIX 规范化。
- `GET /api/v1/conversations/{conversation_id}/artifacts?cursor=&limit=50`：返回该 Conversation Artifact 分页和扫描/交付状态。
- 复用 `GET /api/v1/artifacts/{artifact_id}/preview|download` 和下载 URL 接口，统一校验 Conversation participant、visibility 与 READY/DELIVERED 状态。
- Workspace 修改本身只由员工通过 Harness 文件操作完成；前端不直接提交宿主路径或可写 object_ref。

状态：Workspace=`INIT -> READY -> LEASED -> READY -> DELETING -> DELETED`，失败为 `FAILED`；Workspace 文件=`ACTIVE -> TOMBSTONED -> ACTIVE`（恢复）或 `TOMBSTONED -> GC_PENDING -> DELETED`（超过 7 天）；Artifact=`CREATED -> UPLOADING -> SCANNING -> READY|FAILED|REJECTED`。重复收集返回既有 Artifact；未知写入结果不自动重放运行，只允许 Collector 对相同 Run/摘要幂等重试。

## 权限和凭据边界

- 当前租户成员只能查看自己有权参与的 Conversation 文件；Viewer 可预览/下载 READY Artifact，不可发起 Run、改文件权限或删除 Artifact。
- 租户管理员可配置 WorkspaceProfile 和 Deployment 绑定；新配置仅影响新 Conversation/Session。已有 Session/Run 保持固定快照。
- 文件 MCP 子进程只获得当前 Run 的 WorkspaceRef 能力上下文，服务端从受信仓储解析根目录；不得将宿主路径、ObjectStore 凭据、数据库凭据或 SecretRef 明文传给 Harness。
- 内置 Python MCP 子进程通过本次 Run 的 DSH `env` 显式收到 `AGENT_PLATFORM_WORKSPACE_*` 白名单变量；工作区路径只用于 MCP 本地校验，不进入模型消息、工具结果或持久化 Profile。
- 当前 Run 工具清单包含精确文件操作 allowlist；创建/编辑只作用于管理员已授权的当前工作区，不提供宿主路径、Shell、跨会话引用或外部副作用。删除工具默认不下发，只有管理员单独授权并且用户在本轮明确点名文件时才下发。
- MIME、扩展名、文件大小、文件数、压缩/解析上限在服务端校验；不可执行内容不自动运行。

## 错误、重试、幂等与取消

- 工作区创建/恢复/挂载失败：Run 不启动 Harness，返回 `WORKSPACE_UNAVAILABLE`；不回退宿主目录或 Harness Home。
- 越界路径/配额/不支持文件：文件操作拒绝，记录安全事件，Run 可继续处理其他任务；UI 展示拒绝原因摘要。
- 删除操作只由受控 Workspace Tool 执行；每次调用携带当前工作区 fencing token，且模型只能在用户本轮明确点名文件后选择此工具。重复删除同一路径幂等；恢复目标路径冲突时不覆盖。
- Worker lease 过期：旧 fencing token 不得提交 manifest 或 Artifact 状态；接管 Worker 必须重新校验快照和租约。
- Collector 上传或扫描失败：Artifact 为 FAILED/SCANNING，保留错误类别和 attempt；相同内容摘要重试幂等。
- 用户取消：停止 Harness 后先收集完整且策略允许的文件，再释放 lease；未完成临时文件不标 READY。
- Session workspace_ref：重复保存同一 opaque 引用幂等成功；改绑到其他 Conversation 工作区冲突拒绝，MySQL 更新前使用行锁避免把 unchanged row 的 `rowcount=0` 当作资源缺失。
- Workspace 清理失败：状态保持 DELETING 并进入 GC 重试，不删除仍被 Artifact 引用的 ObjectStore 内容。

## 可观测性

Trace/事件记录 `workspace_created/restored/mounted/released`、文件操作摘要、路径策略拒绝、manifest revision、Collector 扫描计数/字节数、Artifact ID 和错误类别。日志不记文件正文、Secret、绝对路径、签名 URL 或原始 object_ref。指标包含工作区创建/恢复耗时、配额拒绝数、Artifact 收集耗时/失败数、扫描耗时和回收队列年龄。

工作台原型在 `docs/原型/员工对话文件工作区.html`，复用 `docs/原型/海豚调度员工工作台.html`、`frontend/src/features/platform/ConversationWorkbench.tsx` 与 `frontend/src/styles.css` 的浅色三栏层级、松绿/琥珀/砖红状态语义和断点；桌面右栏展示运行快照与会话文件，窄屏改为纵向堆叠。原型含主流程、上传文件、权限只读、空/加载/失败/扫描中/成功状态，全部使用演示数据且不请求真实服务。

文件列表使用有最大高度的独立纵向滚动区域，文件项较多时只滚动列表，不推动消息时间线或 Run 快照；容器具备可访问名称、`tabindex=0` 和明显键盘焦点。窄屏保持既有断点和纵向页面滚动，列表内部仍有明确的高度上限，避免大量产物把消息输入区推到不可达位置。配置原型入口位于 Deployment 运行配置按钮；管理员打开静态演示弹窗，成员模式显示只读策略。

## 迁移与回滚

1. 先上线 WorkspaceProvider 持久化适配和关闭状态的 API；部署配置默认 `NO_FILES`，旧 Session 不改变。
2. 发布新的 WorkspaceProfile 能力和 Artifact Collector；先以内部测试租户灰度，不对现有员工默认启用。
3. 启用新单员工会话；新 Run 固定 WorkspaceProfile、工具权限和清单摘要；新旧会话并行。
4. 回滚时关闭新 WorkspaceProfile/Deployment 能力，停止创建新工作区；已 READY Artifact 继续通过现有权限接口读取。清理 Workspace 前确认 Artifact 引用持久且完成保留期；不删除历史 Artifact。若新增 schema，仅在确认无活动引用后执行 down migration。

## 原型映射与验收

原型路径：`docs/原型/员工对话文件工作区.html`。

| 原型区域/状态 | 实现映射 | 可观察验收 |
|---|---|---|
| 会话文件列表 | `ConversationWorkbench` 文件侧栏 + Conversation workspace API | 展示相对文件名、类型、大小、来源 Run、状态 |
| Deployment 运行配置 | 员工 Deployment 配置入口 + WorkspaceProfile API | 管理员可设文件开关/操作/类型/配额/保留策略；成员只读；旧 Session 不变 |
| 文件删除 | 时间线文件工具事件 | 显示用户指定文件和“已移入 7 天可恢复删除区”结果；恢复需用户在对话中明确请求 |
| 文件同步/扫描 | Artifact Collector 状态 + Artifact API | 扫描中禁用下载，READY 后可预览/下载 |
| 长文件清单滚动 | 文件列表独立滚动区域 | 多文件时列表独立滚动、时间线与快照位置稳定、键盘可聚焦 |
| 租户与只读提示 | Conversation participant 权限 | Viewer 只有预览/下载，无运行或删除控件 |
| 空/加载/错误/成功 | React query 状态 | 空提示、加载反馈、重试和成功 Artifact 一致 |
| 窄屏 | 现有工作台断点 | 面板纵向排列，按钮键盘可达，无横向溢出 |

## 已验证项

- 已只读确认 Workspace/Sandbox 端口、WorkspaceProfile、Session 工作区字段和 Fake Provider 已存在。
- 已只读确认 ObjectStore、ExecutionArtifact、团队 Artifact Collector 及通用预览/下载能力存在。
- 已只读确认单员工 Harness Run 尚未接通工作区、Harness 文件系统插件被禁用，单员工 Artifact 查询 UI 缺失。
- 已通过 Fake ControlPlane Run 完成一次 Workspace lease/Trace/Artifact 收集；Disposable MySQL 8.4 验证工作区文件、MediaAsset、Artifact 版本和 RunSnapshot 重启读取。
- 已实现 Conversation Workspace 与 Artifact 分页 API、Deployment WorkspaceProfile 配置、单员工文件和产物面板、独立滚动、READY 预览/下载和通过员工对话请求恢复；Fake 环境使用独立本地 Workspace/ObjectStore 根目录。
- 已将精确 WorkspaceProfile 版本和文件操作 allowlist 加入 Run API 快照序列化；Fake 单员工 Conversation API 测试覆盖工作区创建及策略快照读取。
- 已实现受控 Python MCP Workspace 工具的相对路径/租约/配额校验；Harness Runtime adapter 仅在固定 RunSnapshot 启用 Workspace 时注入对应操作，仍禁用通用 `tool-fs`、工作目录切换和终端工具。
- 已在本地发布环境通过 DeepSeek Harness stdio MCP 完成真实文件创建；清单出现 ACTIVE 文件、Collector 生成 READY Artifact，预览和下载都返回 HTTP 200。随后修复 MCP 子进程环境注入及同 Session 工作区绑定幂等性。
- 已读取现有员工工作台 HTML 原型、React 结构和 CSS 视觉令牌，作为新原型基线。

## 未验证项

- 并发 Run 取消时文件操作停机，以及 Worker 容器运行时的共享卷挂载和恶意进程隔离。
- Worker 容器真实挂载可恢复 Workspace、租户隔离、并发 fencing、重启后文件保留与 GC。
- 文件扫描器对 MIME 嗅探、恶意文档、超大/稀疏文件、Unicode 路径及压缩炸弹的策略。
- 多实例 Docker Worker 共享卷并发压力、租约到期恢复和宿主进程故障注入。
- 病毒扫描/恶意内容检测；当前扫描仅执行扩展名、MIME、UTF-8/JSON 和配额结构检查。
- Fake Runtime 只验证队列、工作区创建和 Run 快照；本地发布环境已实际验证 DeepSeek Harness 文件生成与前端 Artifact 交付。

## 验证命令

```bash
openspec validate single-agent-conversation-file-workspace --strict
python - <<'PY'
from html.parser import HTMLParser
from pathlib import Path
HTMLParser().feed(Path('docs/原型/员工对话文件工作区.html').read_text(encoding='utf-8'))
print('HTML parser: OK')
PY
node --check <(python - <<'PY'
from html.parser import HTMLParser
from pathlib import Path
class Scripts(HTMLParser):
  def __init__(self): super().__init__(); self.inside=False; self.items=[]
  def handle_starttag(self, tag, attrs):
    if tag=='script': self.inside=True
  def handle_endtag(self, tag):
    if tag=='script': self.inside=False
  def handle_data(self, data):
    if self.inside: self.items.append(data)
p=Scripts(); p.feed(Path('docs/原型/员工对话文件工作区.html').read_text(encoding='utf-8')); print('\n'.join(p.items))
PY
)
git diff --check
```

实现阶段验证还包括：

```bash
python -m pytest backend/tests/test_app_configuration.py backend/tests/test_deployment_runtime_config_api.py backend/tests/test_workspace_api.py backend/tests/test_workspace_artifacts.py backend/tests/test_conversation_workspaces.py backend/tests/test_control_plane_workspaces.py backend/tests/test_migration_preflight.py backend/tests/test_runtime_adapter.py -q
python -m pytest harness-engine/tests/test_workspace_tools.py harness-engine/tests/test_deepseek_engine.py harness-engine/tests/test_mcp_server.py -q
python -m pytest backend/tests/integration/test_mysql_migration_runner.py backend/tests/integration/test_mysql_conversation_workspaces.py backend/tests/integration/test_mysql_catalog_repository.py -q
(cd frontend && npm test -- --run src/features/platform/ConversationWorkbenchPage.test.tsx src/features/platform/ConversationWorkbench.test.tsx --reporter=dot && npm run build)
```

本地验收结果：Fake 控制面和页面 API 形成的 Conversation turn 创建了固定 WorkspaceProfile 工作区；Run API 返回策略快照；桌面 1440px 与窄屏 390px 的浏览器 viewport 无横向溢出，两个文件列表在长内容下独立滚动，Tab 可到达交互控件。MySQL 8.4.10 disposable 验收覆盖 V016 正向迁移、中文 COMMENT、租户隔离、重启后清单恢复和 down migration 保留 Artifact。真实 DeepSeek 模型与外部容器运行时仍未完成本地外部服务验收。
