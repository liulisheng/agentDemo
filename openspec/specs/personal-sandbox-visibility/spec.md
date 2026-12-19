# personal-sandbox-visibility Specification

## Purpose
让用户在个人任务页面识别空闲沙箱的最近使用对话、保留期限与额度占用，并理解可以确认的排队原因。

## Requirements

### Requirement: 查看本人空闲沙箱
系统 SHALL 仅展示当前平台和租户内本人拥有的空闲沙箱摘要及到期时间；最近使用对话仅在有权访问时提供定位信息。

#### Scenario: 空闲实例占用额度
- **WHEN** 本人的沙箱处于 IDLE
- **THEN** 页面显示空闲保留状态、到期时间、最近使用对话或未知来源，并说明该实例仍占个人额度

#### Scenario: 无权访问
- **WHEN** 当前用户查询其他用户或租户的实例
- **THEN** 系统不返回该实例及其对话信息

### Requirement: 解释排队原因
系统 SHALL 仅在能够根据任务快照与当前实例状态确认个人额度阻塞时显示对应原因。

#### Scenario: 额度被其他范围的空闲实例占用
- **WHEN** 排队任务无法复用空闲实例且个人额度已满
- **THEN** 页面显示个人额度占用、相关空闲到期时间和说明，明确到期时间不保证任务启动

#### Scenario: 原因无法确认
- **WHEN** 缺少策略、实例关联或状态已变化
- **THEN** 页面显示排队状态，不猜测等待原因

### Requirement: 查询状态反馈
系统 SHALL 在查询失败时显示可重试的错误提示，且在无空闲实例时显示空状态。

#### Scenario: 查询超时
- **WHEN** 沙箱摘要查询失败
- **THEN** 页面提示状态未更新并提供重试

### Requirement: 本人停止空闲沙箱
系统 SHALL 允许沙箱所有者停止本人 IDLE 实例；只有 Provider 确认停止和销毁后才释放额度。

#### Scenario: 主动停止
- **WHEN** 用户确认停止本人空闲实例
- **THEN** 系统原子占有停止操作，销毁实例并返回最新状态

#### Scenario: 实例已被复用
- **WHEN** 用户确认时实例已不是 IDLE
- **THEN** 系统拒绝停止，不影响当前 Run

### Requirement: 区分 Worker 队列和沙箱配额等待
系统 SHALL 显示任务是否需要沙箱，并且仅将可确认的个人额度阻塞标记为沙箱等待。

#### Scenario: 无需沙箱的任务排队
- **WHEN** TRUSTED_WORKER 任务仍处于 QUEUED
- **THEN** 页面说明它在等待 Worker 领取，不显示沙箱配额等待
