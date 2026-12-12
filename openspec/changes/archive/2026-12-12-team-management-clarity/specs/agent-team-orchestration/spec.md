# Spec Delta

## ADDED Requirements

### Requirement: Team management organizes configuration by team and version

系统 SHALL 在当前租户范围内按团队聚合团队目录，并在详情中独立选择 TeamVersion；成员运行配置、团队策略和版本历史必须分区呈现，所选团队、版本和版本状态必须持续可见。

#### Scenario: 管理员浏览已有团队版本
- **WHEN** 管理员打开团队管理页并选择一个团队
- **THEN** 页面按团队展示目录项，在详情内选择该团队的 TeamVersion，并在成员配置、团队策略和版本历史分区间切换

#### Scenario: 从已发布版本创建草稿
- **WHEN** 管理员选择已发布 TeamVersion 并创建草稿
- **THEN** 页面切换到新草稿并清楚显示草稿状态、当前修改对象和保存/校验发布操作；已有 Conversation 继续使用创建时固定的版本

### Requirement: Team management actions follow version and permission boundaries

系统 SHALL 依据 `can_manage` 与所选 TeamVersion 状态呈现可用操作；只读成员只能查看配置快照，已发布版本不得原地编辑，草稿保存和发布仍需遵守现有服务端校验。

#### Scenario: 只读成员查看已发布版本
- **WHEN** 当前用户没有团队管理权限并打开团队管理页
- **THEN** 页面显示当前租户可访问的团队、版本和配置摘要，不显示新建、创建草稿、保存、取消或发布操作

#### Scenario: 管理员查看已发布版本
- **WHEN** 管理员选择一个已发布 TeamVersion
- **THEN** 配置字段以只读快照呈现，并仅提供创建新草稿等现有允许的操作

#### Scenario: 管理员编辑草稿
- **WHEN** 管理员选择 DRAFT TeamVersion
- **THEN** 可编辑字段与固定操作区只作用于当前草稿；策略字段保存前可重置回加载时的草稿值，成员添加/移除明确提示为立即写入草稿；保存或发布失败时保留所选团队、版本及输入值并显示具体错误

### Requirement: Team management states provide clear next actions

系统 SHALL 为团队管理页提供可辨识的加载、无团队和读取失败状态；空状态按权限说明可执行的下一步，读取失败时保留上下文并提供重试。

#### Scenario: 租户尚无团队
- **WHEN** 当前租户团队目录成功读取但没有团队
- **THEN** 管理员看到创建第一个团队的入口，普通成员看到无可查看团队的说明且没有写入操作

#### Scenario: 团队读取失败
- **WHEN** 团队列表或所选版本读取请求失败
- **THEN** 页面显示对应错误和重试操作，不清空当前租户或已选团队上下文
