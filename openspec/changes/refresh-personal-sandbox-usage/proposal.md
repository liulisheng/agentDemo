# Proposal

## Why

用户保存个人并发偏好后，偏好字段立即显示新值，但“当前 Run 槽位”可能仍显示缓存的旧上限；手动刷新也没有刷新偏好查询。服务端已返回正确的 `effective_limit`，页面未及时重新读取。

## What Changes

- 保存成功后立即重新读取本人槽位用量，显示服务端最新有效上限和当前活动槽位数。
- 页面“刷新”操作同时刷新偏好、槽位用量和任务列表；偏好/用量定期同步，避免其他页面或会话改值后长期显示旧数据。
- 保持期望偏好与有效上限分开显示；例如期望 5、Provider 有效上限 2 时，控件显示 5，槽位摘要显示 `/ 2`。
- 不修改并发仲裁、Provider 上限、API 契约或沙箱生命周期。

## Capabilities

### New Capabilities

- `personal-sandbox-usage-refresh`: 我的任务页刷新个人偏好及槽位用量，且文案区分期望值与服务端有效上限。

### Modified Capabilities

无。

## Impact

更新 `frontend/src/features/runs/MyTasksPage.tsx`、现有 React 组件测试、`docs/原型/用户级沙箱并发槽位.html` 和中文功能说明；API 字段和数据库结构不变。原型路径保持为 `docs/原型/用户级沙箱并发槽位.html`，实现映射为偏好保存成功后刷新 `personal-sandbox-usage`，手动刷新同时刷新 `personal-sandbox-concurrency`。
