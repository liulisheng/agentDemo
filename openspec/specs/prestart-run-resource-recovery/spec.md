# prestart-run-resource-recovery Specification

## Purpose
使预启动 Run 的队列、Sandbox 和 Workspace 租约保持一致；一次可重试的准备失败不能永久阻塞同一用户的其他对话。

## Requirements

### Requirement: 预启动排队释放本次 Run 的 Workspace 预留
系统 SHALL 在 Run 尚未进入 Runtime、但准备 Sandbox 或领取槽位时返回可重试队列状态的情况下，释放本次 Run 成功取得的 Workspace 租约；系统 MUST NOT 释放其他 Run 持有的租约。

#### Scenario: Sandbox 槽位已满
- **WHEN** Run 已预留一个或多个 Workspace，但用户 Sandbox 槽位已满
- **THEN** Run 保持 QUEUED，并释放该 Run 获取的 Workspace 租约
- **AND** 已运行的 Sandbox、Runtime 和其他 Run 的 Workspace 租约保持不变

#### Scenario: 准备过程中存储操作异常
- **WHEN** Run 在 Runtime 启动前遇到可重试的 Sandbox/Workspace 仓储异常
- **THEN** 系统释放已确认由该 Worker 与 fencing token 持有的部分 Workspace 租约
- **AND** 不把未确认停止的 Sandbox 或 Runtime 标为可复用

### Requirement: 空槽位检查兼容仍由 Run 租约持有的宿主
系统 SHALL 在尝试空宿主回收时保留由有效 Run lease 持有的 RUNNING Sandbox，不因空槽位而执行错误状态迁移。

#### Scenario: 空槽位检查遇到旧式 Run lease
- **WHEN** Sandbox 状态为 RUNNING、仍有当前 Run/Worker lease 且没有 slot lease
- **THEN** 回收检查返回宿主仍运行，不抛出未处理异常、不停止宿主
- **AND** 等待该 Run lease 正常释放或由到期 fencing 回收器接管

### Requirement: 过期预启动资源可恢复
系统 SHALL fencing 并收敛已过期的预启动 Run Sandbox lease；过期 Workspace lease 可由后续授权 Run 重新领取。

#### Scenario: 预启动 Run 过期且未启动 Runtime
- **WHEN** Run 保持 QUEUED/STARTING、Sandbox lease 已过期且未关联活动 slot
- **THEN** Worker 回收器 fencing 并停止该 Sandbox
- **AND** Workspace lease 到期后允许后续 Run 按 FIFO 领取
- **AND** 已完成或 UNKNOWN Run 不会被自动重放

### Requirement: 个人槽位额度归属提交者
系统 SHALL 使用 Run 的已认证提交者读取偏好并统计个人槽位；Worker ID 只标识执行租约持有者，不代表槽位所有者。

#### Scenario: 不同 Worker 领取同一用户的 Run
- **WHEN** 多个 Worker 为同一提交者领取 Run
- **THEN** 所有 Worker 的槽位 claim 共用该提交者的个人有效上限
- **AND** Worker ID 变化不会创建新的默认额度或绕过用户 cap

### Requirement: 同容器 Runtime 槽位可靠返回结果
系统 SHALL 在同一个 Sandbox 容器内为 Run Runtime 建立独立可取消的进程组；Runtime 成功或确定失败时必须经 Provider IPC 返回对应结果帧，不得仅因进程组初始化失败而被误判为 UNKNOWN。

#### Scenario: Run Runtime 在同一容器启动
- **WHEN** Provider 通过 `docker exec` 启动固定 Runtime 入口
- **THEN** 固定入口派生独立 session leader 并绑定 fencing PID
- **AND** Run 专属 exec tmpfs native-cache 路径传递给 Harness 子进程
- **AND** 成功结果帧返回后 Run 进入 SUCCEEDED，停止该槽位不停止宿主

#### Scenario: Remote Controller 转发 Run native-cache 路径
- **WHEN** Worker 通过 Remote Docker Controller 在槽位中执行 Runtime
- **THEN** Controller 将已创建的 Run native-cache 目录原样传给 Harness 子进程
- **AND** Runtime IPC 的成功结果帧经 WebSocket 返回 Worker

#### Scenario: 独立进程组无法建立
- **WHEN** Provider 无法建立可取消的 Run 进程组或拿不到结果帧
- **THEN** Run 使用稳定的失败/未知分类，PID/槽位清理遵循 fencing 规则，不自动重放 Run
