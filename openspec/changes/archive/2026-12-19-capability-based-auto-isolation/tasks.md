# Tasks

## 1. 策略与能力分类

- [x] 1.1 增加 AUTO_CAPABILITY 策略值与兼容解析；旧配置和默认策略仍为强制沙箱，验证 `tests/test_execution_isolation_policy.py`。
- [x] 1.2 实现服务端 fail-closed 能力分类，覆盖纯模型、固定只读、Workspace、MCP、代码/依赖安装、写工具及未知能力；验证专用分类单元测试及 resolver 测试。
- [x] 1.3 在 RunSnapshot 固定选择策略标记、有效隔离模式和规则版本；验证旧 Snapshot 读取及 MySQL 往返保留原选择。
- [x] 1.4 Worker 领取时复核 Runtime 能力、快照与平台隔离下限；相关 Worker、resolver 与 fail-closed 策略测试通过。

## 2. 配置界面、原型与中文说明

- [x] 2.1 更新 `docs/原型/按能力自动选择执行隔离.html`，覆盖管理员/成员只读、主流程、加载、空、错误、冲突、成功和窄屏；HTML parser 与脚本语法检查通过。
- [x] 2.2 在 `DefaultRuntimeEnvironment` 和 Deployment 配置接入 AUTO_CAPABILITY 管理配置及成员只读展示；租户组件与 Deployment 键盘交互测试通过。
- [x] 2.3 更新 `docs/按能力自动选择执行隔离说明.md` 与 OpenSpec 验收记录；权限、平台下限、能力清单和失败状态描述一致。
- [x] 2.4 按原型实现与视觉/交互验收：核对 760px/680px 响应式断点与单列/换行规则，管理员保存、成员只读组件测试通过，Deployment 自动模式可用键盘 Space 选择。

## 3. API 与租户安全

- [x] 3.1 扩展策略 API 对 AUTO_CAPABILITY 的验证与序列化；验证管理员成功、成员拒绝、非法策略拒绝及乐观版本冲突。
- [x] 3.2 验证跨租户策略和 Run 查询不可见，客户端伪造能力/模式不改变服务端分类；相关 API 与权限测试通过。

## 4. 集成验证

- [x] 4.1 执行后端相关测试、前端组件测试和构建；`openspec validate capability-based-auto-isolation --strict` 与 `git diff --check` 全部通过。
- [x] 4.2 执行 MySQL 集成测试验证旧 JSON 策略与新 RunSnapshot 往返；确认无 schema 变化，并记录尚未验证的真实 Provider。

## Workflow follow-up

- 规格同步通过且全部实施任务完成后归档 change，再提交并推送。
