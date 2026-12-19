# run-queue Specification

## Purpose
让用户在员工对话工作台统一查看自己尚未开始的单员工 Run，并及时取消不再需要的排队任务，同时保持租户边界、提交者权限和既有 Run 状态语义。

## Requirements

### Requirement: User can list their queued employee runs
系统 SHALL 在员工对话工作台提供当前认证用户跨所有单员工 Conversation/Session 的排队 Run 列表；列表只包含该用户提交且仍为 `QUEUED` 的 Run，并按排队时间稳定排序。

#### Scenario: List queued runs across conversations
- **WHEN** 用户打开“我的排队任务”入口
- **THEN** 系统返回当前 platform、tenant 和 user 范围内的 QUEUED 单员工 Run，显示员工、所属对话或 Session、排队时间和状态

#### Scenario: No queued runs
- **WHEN** 当前用户没有可见的 QUEUED 单员工 Run
- **THEN** 工作台显示明确空状态，不把其他用户、其他租户或已结束 Run 混入列表

#### Scenario: Queue contains more runs than one page
- **WHEN** 当前用户的排队 Run 超过单页数量
- **THEN** 系统提供稳定游标分页，翻页时不重复或遗漏同一排队时刻的 Run

#### Scenario: User reads queue details
- **WHEN** 用户读取一项排队任务
- **THEN** 系统只返回完成排队管理所需的安全摘要，不返回 Prompt、Message 正文、Run 结果正文、SecretRef 或凭据

### Requirement: User can cancel a queued run they submitted
系统 SHALL 仅允许 Run 原提交者取消自己的 QUEUED Run；取消 QUEUED Run 后 Worker 不得再领取该 Run。

#### Scenario: Cancel a queued run
- **WHEN** Run 提交者确认取消仍为 QUEUED 的列表项
- **THEN** API 将 Run 置为 `CANCELLED`，列表移除该项，并向用户确认已取消排队

#### Scenario: Another user tries to cancel a queued run
- **WHEN** 其他用户或其他租户身份请求取消该 Run
- **THEN** API 按稳定未授权/资源不存在语义拒绝请求，Run 状态不变且不泄露 Run 是否存在

#### Scenario: Worker claims the run before cancellation
- **WHEN** 用户点击取消后 Worker 已将 Run 领取为 `STARTING` 或 `RUNNING`
- **THEN** 系统按现有 Run 取消契约返回 `CANCELLING` 或最新状态，工作台明确说明任务已开始并正在取消，不误报为“已取消排队”

#### Scenario: User repeats cancellation
- **WHEN** 用户重复取消已取消或已结束的 Run
- **THEN** API 返回当前 Run 状态，不重复触发 Runtime、副作用或新的取消操作

### Requirement: Queue view reflects loading and mutation outcomes
系统 SHALL 为个人排队列表展示加载、空、成功、错误、刷新和取消中的状态；读取失败时保留可重试入口，取消结果通过 Run 服务端状态确认。

#### Scenario: Queue request fails or times out
- **WHEN** 排队列表查询失败或超时
- **THEN** 工作台显示可重试错误，不显示虚构的空列表或取消成功状态

#### Scenario: Queue changes after opening the view
- **WHEN** Run 被 Worker 领取、取消或完成
- **THEN** 工作台在列表刷新或取消后重取时更新对应状态和队列数量

#### Scenario: Cancel request is pending
- **WHEN** 用户已确认取消且 API 尚未返回
- **THEN** 该项显示取消进行中并禁用重复提交，API 失败时恢复操作入口并显示可理解错误
