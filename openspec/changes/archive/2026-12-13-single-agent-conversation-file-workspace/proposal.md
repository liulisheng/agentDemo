# Proposal

## Why

数字员工对话目前没有可写的会话工作区，DeepSeek Harness 的文件系统内置工具也被禁用；员工即使在回复中给出文件正文，也不会形成可预览或下载的交付物。用户需要像 DSH Web 一样通过自然语言创建、读取和编辑文件，并能在同一 Conversation 中持续使用这些文件。

## What Changes

- 为单员工 Conversation/Session 提供租户隔离、按策略保留的工作区，并通过 opaque 引用交给 Harness Runtime；不向模型或浏览器暴露宿主路径。
- 仅在显式工作区策略允许的目录内开放 Harness 文件操作；可选允许员工响应用户明确指定的删除指令，删除限当前 Conversation 工作区并可恢复 7 天；默认不开放终端、任意宿主文件或网络能力。
- Run 完成时收集新增/修改文件，扫描并登记为租户范围 Artifact，提供预览、下载、来源和状态；已有 Conversation 文件可按权限重新挂载到后续 Run。
- 员工对话工作台增加文件工作区/产物展示，呈现文件变更、同步状态、权限、扫描、空/加载/错误和成功状态。
- 新增员工对话文件工作区独立 HTML 原型，并补齐中文架构、流程、数据、API/状态、权限和验收说明。
- 本期只覆盖单员工 Web Conversation 的文本类文件；浏览器工具、团队工作区、代码仓库 Checkout、任意 Shell/终端、外部 IM 投递和知识库索引为后续阶段。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `workspaces-and-sandboxes`：增加单员工 Conversation 工作区授权、持久化边界、文件变更收集和清理行为。
- `media-and-artifacts`：增加单员工 Run 文件变化到 Artifact 的收集、扫描、预览、下载和 Conversation 保留行为。
- `conversations-and-channels`：增加单员工工作台文件列表、会话文件复用及文件操作状态的可观察行为。

## Impact

- 影响 `HarnessRuntimeAdapter`、DeepSeek Harness 工具策略、WorkspaceProvider/SandboxProvider、Run Worker、Artifact Collector、ObjectStore 以及 Conversation/Artifact API。
- 影响员工运行工作台 React 页面与 CSS；原型路径为 `docs/原型/员工对话文件工作区.html`，实现映射和验收基线记录在 design/tasks。
- 需要确定工作区生命周期和租户配额；若需要新增或变更 MySQL schema，SQL 仅放入 `docs/migrations/`，包含中文表/字段 COMMENT、正向迁移和回滚边界。
- 本期不连接真实文件系统、浏览器或模型；HTML 原型仅使用演示数据。实现阶段仍需验证 DeepSeek Harness 文件工具的 SDK 契约、工作区挂载和真实 Artifact 收集链路。
