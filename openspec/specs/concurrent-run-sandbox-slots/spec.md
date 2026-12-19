# concurrent-run-sandbox-slots Specification

## Purpose
让同一用户的多个对话在用户级沙箱环境中并发运行，同时保持每个 Run 的独立安全边界和可恢复租约。

## Requirements

### Requirement: 多个 Run 独立并发槽位
系统 SHALL 在启用并发且 Provider 支持隔离槽位时，复用同一用户独享的 SandboxInstance，在同一个 Docker 容器内为不同 Run 分配独立执行租约、fencing token、进程树和取消目标；文件范围遵守既有复用策略。

#### Scenario: 同一用户两个对话并发运行
- **WHEN** 用户并发提交两个兼容的 Run 且并发额度大于一
- **THEN** 两个 Run 可同时进入独立执行槽位，不相互等待对方完成
- **AND** Docker 中只存在一个承载该 SandboxInstance 的容器，不因槽位新增容器
- **AND** 个人有效槽位上限为 1 时第二个 Run 保持排队，且不会启动 Runtime 进程
- **AND** 第二个 Run 复用同一 sandbox_instance_id，不创建第二个用户沙箱实例

#### Scenario: 单 Run 控制不影响其他槽位
- **WHEN** 一个 Run 正在执行时其租约有效
- **THEN** 其他 Run 不能终止其进程树或释放其出站租约；PER_USER 工作区仍按既有策略共享

### Requirement: 并发槽位执行上下文隔离
系统 SHALL 在同一 SandboxInstance 内为每个 Run 提供独立进程树、工具调用上下文、出站租约、fencing token 和取消目标；工作区可见性继续遵循既有复用范围。

#### Scenario: PER_USER 工作区语义
- **WHEN** 两个 Run 使用 PER_USER 复用策略
- **THEN** 它们按现有策略共享本人工作区，但进程树、工具调用、出站授权和取消操作仍按 Run 隔离

### Requirement: Session 后续 Run 恢复 Harness Home
系统 SHALL 为每个 Session 持久化独立 Harness Home，使该 Session 的后续 Run 在新的 slot 和新的 SandboxInstance 中继续运行；不同 Session 的 Harness Home MUST 相互隔离。

#### Scenario: 已完成对话继续运行
- **WHEN** 一个 Session 的 Run 已成功完成，之后用户在同一 Conversation 提交新 Run
- **THEN** 新 Run 通过新的隔离执行进程运行，并恢复该 Session 的 Harness Home
- **AND** 新 Run 的 Harness Home 标识与 Conversation Session 稳定关联，不依赖旧进程槽位或旧 SandboxInstance 存活

#### Scenario: 不同 Session 并发
- **WHEN** 同一用户的不同 Conversation 同时执行
- **THEN** 每个 Run 的 Runtime 使用其所属 Session 的 HOME 路径，不会自动复用其他 Session 的 Harness 状态
- **AND** 文档明确同用户进程共享一个容器 UID，Session HOME 路径不是针对同用户恶意 Runtime 的安全边界

#### Scenario: 跨用户或租户隔离
- **WHEN** 不同用户或租户尝试访问共享宿主槽位或文件
- **THEN** 系统拒绝跨用户/租户访问

#### Scenario: 取消一个并发 Run
- **WHEN** 用户取消一个仍在同一 SandboxInstance 中运行的 Run
- **THEN** Provider 只终止该 Run 的执行进程并释放其槽位，其他 Run 和宿主保持运行

#### Scenario: Provider 不支持并发执行控制
- **WHEN** Provider 无法单独追踪、续租和取消一个 Run 的执行进程
- **THEN** 系统不启用共享宿主并发，按原串行或独立沙箱策略执行

### Requirement: 并发额度和公平排队
系统 SHALL 将每用户活动槽位限制在快照额度内，并在额度可用时按稳定队列顺序领取。

#### Scenario: 用户槽位达到上限
- **WHEN** 用户所有并发槽位已占满
- **THEN** 后续 Run 保持 QUEUED，清楚标记等待用户沙箱槽位，不错误归类为 Worker 离线

#### Scenario: 释放一个槽位
- **WHEN** Run 完成且 Runtime 已停止
- **THEN** 系统先确认释放该 Run 槽位，再允许下一个符合条件的 Run 领取

### Requirement: 槽位租约过期恢复
系统 SHALL 使用独立 fencing token 处理每个执行槽位的租约续租、释放和过期恢复。

#### Scenario: 单一槽位租约过期
- **WHEN** 一个 Run 槽位租约过期
- **THEN** 系统只围栏并收敛该 Run，不中断同一沙箱宿主上的其他有效槽位

#### Scenario: 迟到 Worker 写入
- **WHEN** 旧 Worker 在槽位被围栏后尝试提交结果
- **THEN** 系统拒绝迟到结果且不修改其他 Run 状态

### Requirement: 共享工作区收集保持已确认结果
系统 SHALL 在 PER_USER 槽位共享工作区时，仅允许同一活动 SandboxInstance 中、且被两个 Run 同时授权的 sibling slot 读取共享 Workspace 文件清单。Runtime 已返回确定终态后，旁路共享文件收集失败 MUST NOT 将 Run 改写为 UNKNOWN。

#### Scenario: 并发对话收集 sibling Workspace 文件
- **WHEN** 当前 Run 收集同一用户另一活动 Conversation 的工作区文件
- **THEN** Collector 验证 owner 与 sibling 的槽位仍活动、同宿主且都授权该 Workspace 后读取文件
- **AND** 读取和登记文件沿用 owner lease 的 fencing token，并将写入归属记录到当前 Run

#### Scenario: Runtime 已完成但共享文件收集失败
- **WHEN** Runtime 已返回结果而共享 Workspace Collector 因 fencing 或存储问题失败
- **THEN** Run 保留 Runtime 的已确认终态
- **AND** 系统记录脱敏的共享收集失败日志，不自动重放 Runtime
