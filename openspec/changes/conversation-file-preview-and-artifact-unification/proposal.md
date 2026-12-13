# Proposal

## Why

员工工作台目前把同一文件分别放在“工作区文件”和“交付产物”两个列表里，用户容易把它们当成两份独立文件；窄右栏里的预览区域也难以阅读长文。需要把文件身份、工作区副本和不可变交付版本放在同一个可理解的浏览路径中。

## What Changes

- 将右侧会话文件区域合并为一个“会话文件”列表；同一工作区文件与其最新 Artifact 只显示一个主条目，并明确标记“工作区可继续编辑”和 Artifact 扫描/就绪状态。
- 未与当前工作区副本直接关联的不可变 Artifact 放入默认折叠的历史交付版本区；仅 READY 版本提供预览和下载，失败或扫描中的版本显示状态，不提供不可用操作。
- 将文件预览从窄侧栏移入大尺寸模态预览；弹窗标题和关闭操作保持可见，正文区域独立滚动，支持键盘关闭和窄屏布局。
- 保留当前租户、Conversation participant、Viewer 只读、文件恢复请求和 Artifact 授权语义；本期不新增文件写入、Artifact 删除或存储 API。

## Capabilities

### New Capabilities

无。

### Modified Capabilities

- `conversations-and-channels`：合并 Conversation 文件入口，明确工作区文件和 Run 快照交付版本的呈现与导航关系。
- `media-and-artifacts`：READY Artifact 预览使用可滚动的大尺寸预览界面，长内容仍可完整阅读。

## Impact

- 影响 `frontend/src/features/platform/ConversationWorkbench.tsx`、样式、工作台 API 数据映射和组件测试。
- 更新 `docs/原型/员工对话文件工作区.html`，并同步中文文件交付说明。
- 不改变数据库、Artifact 生命周期、API 路由、租户权限或 Worker 文件操作边界。
- 验收基线为 1440px 桌面和现有窄屏断点；原型只用演示数据，不连接真实服务。
