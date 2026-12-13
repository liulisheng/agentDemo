# media-and-artifacts Specification

## Purpose

为图片、文件、音频、视频和 Runtime 产物提供租户隔离、可处理、可审计的对象存储能力，并允许平台通过配置选择本地或外部对象存储后端。

## Requirements

### Requirement: Object storage backend is configurable
系统 SHALL 支持 local、s3、minio、oss 和 cos 存储提供方，并通过 StorageProfile 显式选择当前 platform、tenant 或 project 的后端。

#### Scenario: Local development storage
- **WHEN** 环境配置 provider 为 local
- **THEN** 上传内容写入配置的本地存储根目录，并通过受控上传/下载接口访问

#### Scenario: External storage selection
- **WHEN** 租户绑定 minio、oss、cos 或 s3 StorageProfile
- **THEN** 新上传使用该后端生成的受控地址，且不写入本地存储

### Requirement: Storage selection does not silently fallback
系统 SHALL 在选定存储后端不可用、配置无效或凭据缺失时返回明确错误，不自动切换到其他后端。

#### Scenario: External storage unavailable
- **WHEN** OSS 凭据无效或对象存储不可访问
- **THEN** 上传或读取失败并保留可重试状态，不产生本地副本

### Requirement: Media upload uses an intent and tenant-safe object reference
系统 SHALL 在上传前创建租户范围 upload intent，并由服务端生成不可猜测的 object_ref；客户端不能提交宿主路径或任意对象键。

#### Scenario: Upload completion
- **WHEN** 客户端完成文件上传并提交 upload_id
- **THEN** 系统校验租户、哈希、大小和 intent 状态后发布 MediaAsset

### Requirement: Media lifecycle is observable
系统 SHALL 支持 INIT、UPLOADING、UPLOADED、SCANNING、PROCESSING、READY、FAILED、REJECTED 和 DELETED 状态，并记录处理错误和重试信息。

#### Scenario: Processing failure
- **WHEN** OCR、ASR、转码或安全扫描失败
- **THEN** MediaAsset 标记 FAILED 或 REJECTED，记录错误类别并允许符合策略的重试

### Requirement: Object references are tenant scoped
系统 SHALL 对 MediaAsset、派生文件、Runtime 产物和删除任务执行 platform_id + tenant_id 授权，读取不能跨租户。

#### Scenario: Cross-tenant object read
- **WHEN** 用户使用其他租户的 asset_id 或 object_ref 读取对象
- **THEN** 系统按不存在处理并拒绝底层对象读取

### Requirement: Deletion and garbage collection are retryable
系统 SHALL 先撤销对象读取，再将原始文件和派生文件引用加入可重试 GC 队列，清理失败不得阻塞数据库删除事务。

#### Scenario: Retry object deletion
- **WHEN** 外部对象存储暂时拒绝删除
- **THEN** GC 任务保存稳定错误码、重试次数和下一次执行时间，并最终完成清理

### Requirement: Platform storage is the canonical source for conversation attachments
系统 SHALL 将需要持久化、审计、复用或跨 Runtime 使用的对话附件保存为平台 MediaAsset；Runtime Workspace 或供应商文件引用只能作为执行副本或 opaque 引用。

#### Scenario: Attach file to a message
- **WHEN** 用户向 Codex、DeepSeek 或其他 Runtime 对话上传文件
- **THEN** 平台创建 MediaAsset 和 MessageAttachment，并把 RuntimeAttachmentRef 交给 RuntimeAdapter

#### Scenario: Runtime workspace cleanup
- **WHEN** Runtime 完成 Run 并清理 Workspace
- **THEN** 平台 MediaAsset 仍按保留策略可读取，除非用户或策略已请求删除

### Requirement: Attachment retention is explicit
系统 SHALL 支持 EPHEMERAL、SESSION、CONVERSATION 和 KNOWLEDGE_BASE 保留策略，并在创建附件时记录策略。

#### Scenario: Ephemeral code attachment
- **WHEN** 代码 Agent 使用 EPHEMERAL 文件完成 Run
- **THEN** 系统在宽限期后清理执行副本和不再引用的对象，但保留必要的审计元数据

#### Scenario: Conversation attachment reuse
- **WHEN** 后续 Run 引用 CONVERSATION 附件
- **THEN** 系统重新校验租户授权后从平台 ObjectStore 生成新的 RuntimeAttachmentRef

### Requirement: Runtime attachment conversion is engine-specific
系统 SHALL 由 RuntimeAdapter 将平台 MediaAsset 转换为目标引擎支持的图片、文件、音频、视频或派生文本输入，不要求不同引擎共享私有文件格式。

#### Scenario: Unsupported video input
- **WHEN** 目标 Runtime 不支持原始视频输入
- **THEN** 系统使用已授权的 ASR、关键帧或摘要派生内容，并记录转换结果和限制

### Requirement: Task outputs become tenant-scoped execution artifacts

系统 SHALL 将团队 Task 或单员工 Run 产生的文本、结构化结果、文件、图片、SQL、补丁和报告登记为带有 Conversation、Task、Run、Attempt、EngineProvider 和 ModelRoute 来源的 ExecutionArtifact。

#### Scenario: Register a file output
- **WHEN** Worker 为 Task 生成 `sales-summary.csv`
- **THEN** 系统将文件写入授权 ObjectStore，创建 MediaAsset 和 ExecutionArtifact，并记录 SHA-256、类型、大小、来源任务和引擎

#### Scenario: Runtime returns only text
- **WHEN** Runtime 只返回文本结果而没有文件
- **THEN** 系统保存 TaskOutput 摘要，并允许汇总 Agent 或用户在 Conversation 中查看，不强制创建空文件 Artifact

### Requirement: Artifact lifecycle is visible and retryable

系统 SHALL 为 ExecutionArtifact 提供 `CREATED`、`UPLOADING`、`SCANNING`、`READY`、`DELIVERING`、`DELIVERED`、`FAILED` 和 `EXPIRED` 状态，并记录处理错误和重试信息。

#### Scenario: Artifact scanning is pending
- **WHEN** 文件已上传但安全扫描尚未完成
- **THEN** 工作台显示扫描中，文件不能进入外部交付包，但任务状态和其他已就绪 Artifact 不受影响

#### Scenario: Artifact processing fails
- **WHEN** 文件扫描、打包或预览处理失败
- **THEN** Artifact 标记 FAILED，记录稳定错误类别，并提供符合策略的重试入口

### Requirement: Artifact delivery uses a manifest and idempotency

系统 SHALL 通过 Delivery Manifest 描述最终答复、任务结果、产出物来源和交付范围，并以租户、Artifact、渠道和幂等键防止重复交付。

#### Scenario: Confirm web delivery
- **WHEN** 用户确认交付两个 READY Artifact
- **THEN** 系统创建带幂等键的 ArtifactDelivery，更新交付状态并在 Conversation 中展示待发送或已发送结果

#### Scenario: Repeat delivery request
- **WHEN** 客户端使用同一幂等键重复发起相同交付
- **THEN** 系统返回原交付结果，不创建重复的外部消息或交付记录

### Requirement: Partial orchestration failure preserves completed artifacts

系统 SHALL 在部分任务失败时保留已完成 Artifact，最终交付清单必须区分已交付、可交付、扫描中、失败和未生成的产出物。

#### Scenario: Deliver completed outputs after a task failure
- **WHEN** T2 成功生成 CSV、T3 因 Worker 故障失败且 T4 尚未执行
- **THEN** 工作台显示 `PARTIAL_FAILED`，允许用户预览或交付 T2 的 CSV，并显示 T3 的失败原因

#### Scenario: Cancelled task output
- **WHEN** 用户取消正在生成的 Artifact 对应 Task
- **THEN** 未完成 Artifact 不进入 READY 或外部交付，已完成的 Artifact 按保留策略继续可读

### Requirement: Artifact preview and download enforce visibility

系统 SHALL 按 platform、tenant、Conversation 参与关系、Artifact visibility 和用户角色授权预览、下载、加入交付包和外部投递。

#### Scenario: Viewer reads an artifact
- **WHEN** Viewer 请求团队 Artifact 的预览或下载
- **THEN** 系统只在该 Artifact 对 Viewer 可见时返回脱敏内容或短期授权 URL，不提供修改、删除或交付操作

#### Scenario: Cross-tenant artifact request
- **WHEN** 用户使用其他租户的 artifact_id 或 object_ref 请求下载
- **THEN** 系统按资源不存在处理，拒绝底层对象读取并不泄露文件存在性

### Requirement: Artifact bundle preserves provenance

系统 SHALL 生成 ZIP、报告包或其他组合交付物时保留每个成员 Artifact 的来源 Task、Run、Attempt、EngineProvider、时间和内容摘要。

#### Scenario: Create a delivery bundle
- **WHEN** 用户选择多个 READY Artifact 创建交付包
- **THEN** 平台生成组合 Artifact 和 Delivery Manifest，并可追溯包内每个文件的来源和 SHA-256

### Requirement: Single-agent Run file changes become conversation artifacts
系统 SHALL 在单员工 Run 完成或产生可交付的部分结果时，收集授权工作区内新增和修改的普通文件，并将每个文件按租户授权保存为带来源和内容摘要的 ExecutionArtifact。

#### Scenario: Register a generated file
- **WHEN** 员工在授权工作区创建 `测试文件.txt` 并成功结束 Run
- **THEN** 系统将文件内容保存至配置的 ObjectStore，创建 MediaAsset 和关联 Conversation、Run、EngineProvider 的 Artifact，并在 Artifact 列表展示扫描状态

#### Scenario: Register an edited file
- **WHEN** 员工修改 Conversation 工作区中已存在的文件并完成 Run
- **THEN** 系统保存修改后的完整文件为新 Artifact 版本，保留前一 Artifact 和来源关系，不覆盖用户先前已交付的文件

#### Scenario: Runtime returns text without file changes
- **WHEN** Run 只返回文本且工作区文件清单未变化
- **THEN** 系统不创建空文件 Artifact，并正常保存文本答复

#### Scenario: Artifact collection is interrupted
- **WHEN** Run 结束后文件读取、上传、扫描或 Artifact 索引写入失败
- **THEN** 系统显示稳定错误状态和可安全重试步骤，不把未完整保存的文件显示为 READY

### Requirement: Conversation files are delivered with scan and tenant checks
系统 SHALL 仅允许有权访问该 Conversation 的用户预览或下载 READY Artifact，并在文件仍处于扫描或失败状态时阻止下载。

#### Scenario: Preview and download a ready file
- **WHEN** Conversation 参与者请求预览或下载本会话 READY Artifact
- **THEN** 系统校验平台、租户和 Conversation 权限后提供受控预览或短期下载地址

#### Scenario: Artifact scanning is pending or rejected
- **WHEN** 用户请求下载 SCANNING、FAILED 或 REJECTED Artifact
- **THEN** 系统拒绝下载并向工作台返回对应状态和安全错误说明

#### Scenario: Cross-tenant artifact request
- **WHEN** 用户使用其他租户的 Artifact 标识请求预览或下载
- **THEN** 系统按资源不存在语义拒绝请求，不泄露文件名、内容、对象引用或存在性

#### Scenario: Duplicate collection retry
- **WHEN** Worker 使用相同 Run、工作区版本和文件摘要重试收集
- **THEN** 系统返回已有 Artifact 结果，不重复创建内容资产或重复交付记录

### Requirement: Long Artifact previews use a dedicated reading surface
READY Artifact 的预览 SHALL 在独立的大尺寸阅读窗口中显示；文件正文在窗口内滚动，窗口标题和关闭操作保持可见，不得被文件长度裁切。

#### Scenario: Open a long text Artifact
- **WHEN** 用户打开一个内容超过预览窗口高度的 READY 文本 Artifact
- **THEN** 工作台显示包含文件名的独立预览窗口，正文区域可独立纵向滚动，完整内容可读

#### Scenario: Close preview by keyboard
- **WHEN** 用户在预览窗口按 Escape 或聚焦关闭按钮后按 Enter/Space
- **THEN** 预览窗口关闭且焦点回到触发该预览的文件操作

#### Scenario: Preview an Artifact while scanning
- **WHEN** Artifact 状态为 SCANNING、FAILED、REJECTED 或 EXPIRED
- **THEN** 工作台不打开可读正文，并展示对应状态及符合权限的重试信息

#### Scenario: Preview on a narrow screen
- **WHEN** 浏览器处于既有窄屏断点
- **THEN** 预览窗口占用可读的视口区域，正文独立滚动，不产生横向溢出，并保留关闭操作可见

#### Scenario: Viewer opens a visible READY Artifact
- **WHEN** 有权限的 Viewer 打开对其可见的 READY Artifact
- **THEN** 预览窗口只读显示文件内容，不出现编辑、删除或发布操作；越权/跨租户 Artifact 仍按现有授权错误处理

### Requirement: Assistant download references resolve to READY Artifacts
员工答复中的 Markdown 文件引用 SHALL 按显示文件名或目标文件 basename 解析到当前 Conversation 有权访问的 READY Artifact，并显示真实可操作的下载按钮。

#### Scenario: Download link names a READY Artifact
- **WHEN** 员工答复包含 `[文件名](...)` 或 `[下载：文件名](...)` 且当前 Conversation 存在同名 READY Artifact
- **THEN** 工作台将该引用渲染为可点击下载按钮，并使用匹配的 Artifact ID 调用现有授权下载接口

#### Scenario: Linked file is missing or not READY
- **WHEN** 员工答复中的文件名没有对应 Artifact，或 Artifact 状态不是 READY
- **THEN** 工作台显示不可用状态，不根据 Markdown href 访问任意 URL，不发起下载请求
