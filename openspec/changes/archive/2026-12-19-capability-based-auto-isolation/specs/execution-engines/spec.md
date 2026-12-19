# Spec Delta

## ADDED Requirements

### Requirement: Run isolation is selected from resolved capabilities
当管理员为租户或 Deployment 显式启用按能力自动选择时，系统 SHALL 在创建 Run 前仅依据服务端解析的能力确定执行模式，并在 RunSnapshot 中固定有效模式、选择策略标记和规则版本。

#### Scenario: Pure model conversation uses the restricted Worker
- **WHEN** Run 没有 Workspace、MCP、代码执行或工具副作用，且当前平台策略允许受信 Worker
- **THEN** 系统将 Run 固定为受限 Worker 执行，不申请沙箱额度

#### Scenario: Approved read-only capability uses the restricted Worker
- **WHEN** Run 的全部工具能力都属于平台审核的只读 allowlist，且没有 Workspace、MCP、代码执行或依赖安装
- **THEN** 系统将 Run 固定为受限 Worker 执行并记录审核能力集合

#### Scenario: Client cannot declare trusted capabilities
- **WHEN** 客户端请求体试图声明能力分类、跳过沙箱或覆盖隔离模式
- **THEN** 系统忽略或拒绝客户端声明，并只采用服务端解析结果

#### Scenario: Existing Run keeps its pinned isolation mode
- **WHEN** 租户管理员在 Run 创建后修改自动选择策略
- **THEN** 已创建 Run 继续使用其 RunSnapshot 中固定的有效隔离模式，不随配置更新重新分类

#### Scenario: Automatic classification is unknown or unsupported
- **WHEN** 能力解析失败、Runtime 不支持受信 Worker，或平台隔离下限不允许当前选择
- **THEN** 系统不得降低隔离级别；需要隔离的 Run 使用可用沙箱，否则以稳定错误拒绝执行
