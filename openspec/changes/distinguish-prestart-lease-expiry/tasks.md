# 实施任务

## 1. 后端状态数据

- [x] 1.1 RunRecord 读取并序列化现有 started_at；API 契约保持向后兼容，未新增 SQL 字段或 migration。
- [ ] 1.2 MySQL Worker claim 对 started_at 为空的过期 STARTING Run fencing 并安全重新排队一次；再次过期改为 RUN_PRESTART_LEASE_TIMEOUT，不 quarantine Session。

## 2. 前端提示与原型

- [x] 2.1 区分执行前租约过期和执行后远端结果未知；未知场景仍不自动重试。
- [x] 2.2 更新员工对话失败原型并对照实现验收；HTML parser、脚本语法检查通过。
- [x] 2.3 更新中文对话运行状态说明及验收记录。

## 3. 验收

- [ ] 3.1 验证 started_at 空/非空、错误类别缺失、跨租户权限场景；运行前后端相关测试、构建、OpenSpec 和 git diff 检查。
