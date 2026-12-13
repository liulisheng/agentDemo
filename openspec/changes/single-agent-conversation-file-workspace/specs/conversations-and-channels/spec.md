# Spec Delta

## ADDED Requirements

### Requirement: Tenant administrators configure employee conversation file policy
系统 SHALL 在员工专属 Deployment 运行配置中向租户管理员提供工作区文件策略；配置按租户隔离，只有启用并发布的策略才能影响新建 Conversation/Session。

#### Scenario: Administrator enables bounded file workspace
- **WHEN** 租户管理员为员工 Deployment 启用文件工作区并保存有效策略
- **THEN** 系统固定 WorkspaceProfile 版本、允许的读取/创建/编辑/删除操作、文件类型与大小配额和保留策略，并提示仅新 Conversation/Session 生效

#### Scenario: Member views runtime file policy
- **WHEN** 普通成员查看员工 Deployment 或当前 Run 配置
- **THEN** 系统以只读方式显示已授权文件范围、保留策略和配额，不显示配置保存操作或 Secret 明文

#### Scenario: Policy is invalid or worker unsupported
- **WHEN** 管理员选择不支持的配置、超出租户上限的配额或尚未接通的 Workspace/Sandbox Provider
- **THEN** 系统拒绝保存/发布并显示可定位原因，不显示为已启用，也不为新 Session 创建空工作区

### Requirement: Single-agent workbench presents workspace files and Run artifacts
系统 SHALL 在单员工 Conversation 工作台显示当前 Conversation 的工作区文件状态和 Run 产出 Artifact，并提供符合用户权限的预览、下载和变更来源信息。

#### Scenario: Employee creates a file in the current conversation
- **WHEN** 员工 Run 在工作区创建或更新文件
- **THEN** 工作台显示文件名、类型、大小、Run 来源、扫描/同步状态，并在 READY 后提供预览和下载操作

#### Scenario: User uploads a file for editing
- **WHEN** 用户将有权访问的附件加入当前 Conversation 并要求员工编辑
- **THEN** 工作台显示该附件进入工作区的状态；Run 完成后可查看原始文件和编辑后 Artifact 的关联

#### Scenario: Workspace file list is empty
- **WHEN** 当前 Conversation 工作区没有文件且没有待处理 Artifact
- **THEN** 工作台显示空状态和可理解的使用提示，不显示不可用的下载操作

#### Scenario: Workspace or artifact query is loading or fails
- **WHEN** 文件清单或 Artifact 查询处于加载、超时或失败状态
- **THEN** 工作台显示加载或错误反馈、保留消息时间线，并提供有界重试入口

#### Scenario: Read-only member views conversation files
- **WHEN** 具有 Conversation 读取权限但无运行操作权限的成员打开文件面板
- **THEN** 成员可预览和下载授权 READY Artifact，但不能发起新的员工 Run、删除工作区文件或修改权限

#### Scenario: Conversation contains many files
- **WHEN** 当前 Conversation 的文件和 Artifact 数量超过文件面板可视高度
- **THEN** 文件列表在自身滚动容器中显示全部条目，滚动文件列表不移动消息时间线或 Run 快照，且滚动容器可通过键盘访问

#### Scenario: Employee deletes a current conversation file
- **WHEN** 用户在对话中明确要求删除当前 Conversation 工作区内指定文件
- **THEN** 工作台显示该文件移入 7 天可恢复删除区的结果，其他文件和不可变 Artifact 保持不变

#### Scenario: User restores a deleted workspace file
- **WHEN** 用户在保留期内要求员工恢复当前 Conversation 删除区中的文件
- **THEN** 工作台显示恢复结果；存在同名文件时保留两者并要求用户选择目标名称，不覆盖现有内容

#### Scenario: User switches tenant or opens an unrelated conversation
- **WHEN** 用户切换租户或打开未授权的 Conversation
- **THEN** 工作台清除前一 Conversation 的工作区文件并只加载当前租户和 Conversation 授权结果
