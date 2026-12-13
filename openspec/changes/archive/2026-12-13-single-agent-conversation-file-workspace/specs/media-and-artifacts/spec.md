# Spec Delta

## ADDED Requirements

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
