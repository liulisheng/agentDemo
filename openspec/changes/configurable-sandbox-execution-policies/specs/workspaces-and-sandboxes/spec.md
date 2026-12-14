# Spec Delta

## ADDED Requirements

### Requirement: Execution isolation policy is configurable and fixed per Run
系统 SHALL 允许有管理权限的操作者为租户或员工 Deployment 配置执行隔离模式、沙箱复用范围、资源并发上限和空闲回收时间，并将解析后的策略版本固定到新 Run。

#### Scenario: Inherit the tenant policy
- **WHEN** Deployment 选择继承默认策略并创建 Run
- **THEN** 平台将当前有效租户策略版本写入 Run 快照，后续默认策略变更不改变该 Run

#### Scenario: Save an authorized override
- **WHEN** 有管理权限的操作者选择已部署且可用的后端并保存覆盖策略
- **THEN** 平台保存覆盖并在页面展示生效范围、复用模式和后端状态

#### Scenario: Read-only member opens policy
- **WHEN** 无运行配置管理权限的成员查看 Deployment 配置
- **THEN** 平台只展示有效策略，不提供保存或启停控制

### Requirement: Worker execution is limited to trusted capabilities
系统 SHALL 仅允许明确列入平台白名单的固定工具/API Run 在 Worker 上无沙箱执行；任意代码、命令、用户文件访问、依赖安装或未审核插件必须使用沙箱或被拒绝。

#### Scenario: Approved read-only tools run on Worker
- **WHEN** Run 仅请求平台审核的固定只读 API，且策略允许 Worker 执行
- **THEN** Worker 通过受限能力代理执行，不启动沙箱且不暴露宿主路径或长期凭据

#### Scenario: Run requests code or user files without a sandbox
- **WHEN** Run 请求执行代码/命令、访问工作区文件或使用未审核插件，但有效策略为 Worker 无沙箱
- **THEN** 平台拒绝该能力或要求改用沙箱，不在 Worker 宿主机执行

### Requirement: Sandbox reuse scope controls Run ordering and isolation
系统 SHALL 支持按用户、按 Conversation 和按 Run 三种沙箱复用范围；复用范围必须与 Conversation 工作区授权边界一致，并通过用户/租户并发配额控制活动沙箱数。

#### Scenario: Reuse one sandbox per user
- **WHEN** 同一用户的不同 Conversation 提交需要沙箱的 Run，且策略为 PER_USER
- **THEN** Run 按用户串行使用该用户沙箱，沙箱会保留并可访问该用户各 Conversation 的工作区子目录和运行状态；系统必须明确提示该共享边界，且其他用户/租户仍不可访问

实现边界：每个 Conversation 的工作区仍保存在独立目录中。PER_USER 仅将当前用户作为参与者的工作区显式加入同一个沙箱，并按 Conversation ID 的不可逆映射分目录；不得把同租户其他用户的工作区加入，也不得把多个 Conversation 的文件合并到一个目录。每次 Run 授权期间可访问这些目录，UI 明确说明可跨对话读写及运行状态共享。

#### Scenario: Isolate sandboxes per Conversation
- **WHEN** 同一用户的不同 Conversation 提交 Run，且策略为 PER_CONVERSATION
- **THEN** 每个 Conversation 使用独立沙箱，不能读取其他 Conversation 的运行状态或工作区

#### Scenario: Create a fresh sandbox per Run
- **WHEN** Conversation 提交 Run，且策略为 PER_RUN
- **THEN** 平台为该 Run 创建独立沙箱，完成后回收沙箱并按 WorkspaceProfile 保留工作区文件

#### Scenario: Serialize writes to one Conversation workspace
- **WHEN** 同一 Conversation 有多个需沙箱的 Run 同时排队
- **THEN** 同一时间最多一个 Run 获得工作区写租约，其余 Run 等待前一 Run 释放租约

### Requirement: Sandbox resources are quota-bound and reclaimed
系统 SHALL 对用户和租户活动沙箱数、CPU、内存、执行时长和空闲保留时间实施策略限制，并在 Run 结束、超时或取消后回收临时执行资源。

#### Scenario: User concurrency limit reached
- **WHEN** 用户活动沙箱数已达到策略上限并提交新 Run
- **THEN** 新 Run 保持排队并展示配额原因，不为该 Run 额外创建沙箱

#### Scenario: Reuse an idle sandbox before its deadline
- **WHEN** 同一策略范围内的新 Run 在空闲回收期限前到达且沙箱健康
- **THEN** 平台按复用策略复用沙箱并仅授予该 Run 的工作区和短期凭据

PER_USER 的“该 Run 工作区”指当前用户作为参与者的全部 Conversation 工作区目录；PER_CONVERSATION 和 PER_RUN 只授权当前 Conversation 工作区。

#### Scenario: Reclaim an expired idle sandbox
- **WHEN** 沙箱超过空闲期限或管理员触发回收
- **THEN** 平台停止进程、撤销 Run 凭据、清除临时状态并销毁沙箱，保留策略要求保留的工作区数据

### Requirement: Unavailable sandbox backends never downgrade execution
系统 SHALL 仅将已部署并通过安全验收的 Provider 标为可用；策略要求沙箱但所选 Provider 不可用时，Run 必须排队或失败，不能回退到 Worker 宿主执行。

#### Scenario: Sandbox provider is unavailable
- **WHEN** Run 要求沙箱而所选 Provider 状态为 unavailable 或创建超时
- **THEN** 平台将 Run 保持排队或以稳定错误失败，不启动宿主机 Runtime

#### Scenario: Tenant requests another tenant's sandbox reference
- **WHEN** Run 或用户 API 请求引用其他租户/Conversation 的工作区或沙箱
- **THEN** 平台按资源不存在语义拒绝请求并记录授权拒绝事件
