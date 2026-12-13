# Spec Delta

## ADDED Requirements

### Requirement: Conversation files and delivery versions use one file entry

单员工工作台 SHALL 以 WorkspaceFile 和其精确 `artifact_id` 关联的最新 Artifact 合并为一个主条目；未关联到活动 WorkspaceFile 的不可变 Artifact SHALL 放入单独折叠的历史交付版本区，不得仅凭 basename 猜测文件关系。

#### Scenario: Workspace file has a ready Artifact
- **WHEN** 当前 Conversation 中一个活动工作区文件已登记 READY Artifact
- **THEN** 工作台只显示一个主文件条目，标记工作区副本和 READY 版本，并在该条目提供预览与下载操作

#### Scenario: Workspace file has no ready Artifact
- **WHEN** 当前工作区文件还没有 Artifact，或其 Artifact 仍在扫描或已失败
- **THEN** 工作台仍显示一个工作区文件条目及收集/扫描/失败状态，且在 READY 前不显示可用的预览和下载操作

#### Scenario: Historical Artifact is not linked to the current workspace row
- **WHEN** Conversation 含有未被任一活动 WorkspaceFile.artifact_id 引用的历史 Artifact
- **THEN** 工作台将其放在默认折叠的历史交付版本区，并为每个独立 Artifact 显示文件名、来源 Run、扫描状态和 READY 预览/下载操作

#### Scenario: Artifact has no current workspace copy
- **WHEN** 一个历史或已删除工作区文件仅剩保留 Artifact
- **THEN** 工作台仍显示该 Artifact 条目或版本历史，标记无活动工作区副本，并保留所有 READY 版本的读取入口

#### Scenario: Viewer reads the unified file list
- **WHEN** 只读 Conversation participant 打开会话文件区
- **THEN** 工作台允许其查看有权访问的工作区状态和 READY Artifact，但不显示文件写入、删除或策略修改操作

#### Scenario: File list query is empty or unavailable
- **WHEN** 会话文件查询为空、加载中或失败
- **THEN** 工作台分别显示空状态、加载状态或可重试错误状态，不隐藏对话时间线或租户上下文

### Requirement: Conversation file lists refresh after a Run completes

当当前 Conversation 的 Run 进入终态后，工作台 SHALL 重新读取该 Conversation 的 WorkspaceFile 和 Artifact 列表，使本次 Run 收集的文件及时可见。

#### Scenario: Run creates a READY Artifact
- **WHEN** Worker 已完成本次 Run 的 Artifact 收集并将 Run 标记为 SUCCEEDED
- **THEN** 工作台刷新会话文件查询，并显示 ACTIVE 工作区副本及其 READY Artifact 的预览/下载操作

#### Scenario: Run has no file output
- **WHEN** Run 进入终态但没有新增或修改文件
- **THEN** 文件列表刷新后保留既有文件或显示空状态，不保留过期的加载状态

#### Scenario: File query refresh fails
- **WHEN** Run 进入终态后文件列表刷新请求失败
- **THEN** 对话和 Run 结果仍保持可见，文件区显示可重试错误，不将刷新失败解释为文件不存在
