# Spec Delta

## ADDED Requirements

### Requirement: Long Artifact previews use a dedicated reading surface

READY Artifact 的预览 SHALL 在独立的大尺寸阅读窗口中显示；文件正文在窗口内滚动，窗口标题和关闭操作保持可见，不得被文件长度裁切。

#### Scenario: Open a long text Artifact
- **WHEN** 用户打开一个内容超过预览窗口高度的 READY 文本 Artifact
- **THEN** 工作台显示包含文件名的独立预览窗口，正文区域可独立纵向滚动，完整内容可读

#### Scenario: Close preview by keyboard
- **WHEN** 用户在预览窗口按 Escape 或聚焦关闭按钮后按 Enter/Space
- **THEN** 预览窗口关闭且焦点回到触发该预览的文件操作

#### Scenario: Preview an Artifact while scanning
- **WHEN** Artifact 状态为 SCANNING、FAILED、REJECTED 或 EXPIRED
- **THEN** 工作台不打开可读正文，并展示对应状态及符合权限的重试信息

#### Scenario: Preview on a narrow screen
- **WHEN** 浏览器处于既有窄屏断点
- **THEN** 预览窗口占用可读的视口区域，正文独立滚动，不产生横向溢出，并保留关闭操作可见

#### Scenario: Viewer opens a visible READY Artifact
- **WHEN** 有权限的 Viewer 打开对其可见的 READY Artifact
- **THEN** 预览窗口只读显示文件内容，不出现编辑、删除或发布操作；越权/跨租户 Artifact 仍按现有授权错误处理

### Requirement: Assistant download references resolve to READY Artifacts

员工答复中的 Markdown 文件引用 SHALL 按显示文件名或目标文件 basename 解析到当前 Conversation 有权访问的 READY Artifact，并显示真实可操作的下载按钮。

#### Scenario: Download link names a READY Artifact
- **WHEN** 员工答复包含 `[文件名](...)` 或 `[下载：文件名](...)` 且当前 Conversation 存在同名 READY Artifact
- **THEN** 工作台将该引用渲染为可点击下载按钮，并使用匹配的 Artifact ID 调用现有授权下载接口

#### Scenario: Linked file is missing or not READY
- **WHEN** 员工答复中的文件名没有对应 Artifact，或 Artifact 状态不是 READY
- **THEN** 工作台显示不可用状态，不根据 Markdown href 访问任意 URL，不发起下载请求
