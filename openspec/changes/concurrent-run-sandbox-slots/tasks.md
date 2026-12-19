# 实施任务

## 1. 隔离与 Provider 能力

- [x] 1.1 定义 Provider concurrent_isolated_execution capability 和槽位协议；不支持时保持串行并发上限 1。
- [x] 1.2 实现同一 SandboxInstance 内的逐 Run 进程树、工具上下文、模型出站租约及单 Run 取消；PER_USER 文件共享沿用既有语义，并验证跨用户/租户不可访问。
- [x] 1.3 增加资源总预算约束，保证每槽 CPU/内存/PID 总和不超过宿主策略。
- [x] 1.4 为同一 Session 的后续 Run 提供持久且独立的 Harness Home；不同 Session 的 Home 不共享。验证命令：`AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 backend/.venv/bin/pytest -q backend/tests/test_docker_sandbox_provider.py -k docker_execution_slot_persists_harness_home_across_same_session_runs`；验收结果：同一 Session 新 slot 可读回前一 Run 的 Home 标记。

## 2. 数据与调度

- [x] 2.1 创建 docs/migrations/V019__sandbox_execution_slots.sql 与 rollback；每个表列 COMMENT 为中文，索引有中文 COMMENT。
- [x] 2.2 实现原子 slot claim、租约续期、fencing、释放和过期回收；并发领取不能重复分配 Run。
- [x] 2.3 验证租户/用户配额、Worker 公平队列、同 Session 单活动约束及未知槽位隔离。
- [x] 2.4 通过 MySQL information_schema.TABLES/COLUMNS 检查表列注释，并验证索引约束和 EXPLAIN。

## 3. API、界面与文档

- [x] 3.1 增加 max_concurrent_runs_per_user 配置 API 和 UI；默认值为 1，Provider 未验收时禁用大于 1。
- [x] 3.2 在我的任务显示槽位占用/排队原因；不同租户和用户看不到对方槽位。
- [x] 3.3 创建/更新独立 HTML 原型和中文架构、流程、数据模型、API/状态、安全、迁移回滚文档。
- [x] 3.4 按原型逐项验收宽屏、740px 窄屏、键盘、加载/空/失败/权限状态。

## 4. 安全验收与发布

- [x] 4.1 执行槽位进程取消、逐 Run 出站授权、PER_USER 文件范围和跨用户/租户隔离测试；Provider 未通过前保持 feature flag 关闭。
- [x] 4.2 验证多个 Conversation 并发时复用同一 sandbox_instance_id，数据库中每个用户仅有一个活动 SandboxInstance。
- [x] 4.3 执行前后端构建、MySQL migration 集成测试、OpenSpec strict 和 git diff 检查。
- [x] 4.4 在受控验收环境逐级启用并发槽位，记录并发数、延迟、清理失败和回滚演练。
- [x] 4.5 在已完成 Conversation 提交第二轮 Run，确认新 SandboxInstance/slot 可恢复 Session Home；验收结果：两个连续 Run 均 SUCCEEDED，SandboxInstance 审计 ID 相同；Remote Controller canary 也在宿主重建后续跑成功。
- [x] 4.6 按修订规格改为同一宿主容器内执行多个 Run 槽位；Docker 容器数对同一 SandboxInstance 保持为 1，取消只终止对应 Run 进程组。验收：opt-in Docker 测试确认两个槽位引用同一容器、`docker ps` 仅有一个实例容器，停止一个槽位不影响另一个槽位或宿主。
- [x] 4.7 将 MySQL 槽位额度改为用户级跨所有活动 SandboxInstance 原子仲裁；集成验收：偏好/有效上限为 1 时第二个 Run 排队且不会启动 Runtime。验收：MySQL claim 返回空，ControlPlane 单测确认 Provider 仅启动第一个 Run 槽位。
- [x] 4.8 更新中文架构文档并重建发布本地验收栈；`docker ps`、slot API 和 DB 状态共同证明一个容器及正确排队。验收：Docker opt-in 显示双槽同容器，API 返回有效上限 1、DB 偏好为 1 且所有槽位已清理；标准 Compose backend、Sandbox Runtime、Controller、Web 镜像构建成功并已健康重启。
- [x] 4.9 在固定 Sandbox Runtime 镜像上验收 116 个 Conversation Workspace 授权、同一 PER_USER 宿主内两个独立 Conversation 并发执行；验证两者均返回 SUCCEEDED 并完成 slot 清理。命令：`AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 AGENT_PLATFORM_SANDBOX_TEST_IMAGE=agent-platform/sandbox-runtime@sha256:a7cdd905618c131384649a6e28b9b30d6f89d0c8c14fb91607e501dc1ad2843a backend/.venv/bin/python -m pytest -q backend/tests/integration/test_docker_sandbox_provider.py -k 'sandbox_runtime_executor_runs_platform_request_and_discards_run_secret and remote-run-slot-runtime'`。
- [x] 4.10 为 UNKNOWN Runtime 添加安全诊断日志，只记录 Run ID、失败边界、出站次数、HTTP 状态及异常类型；不记录 Prompt、响应正文或凭据。验证：`backend/.venv/bin/python -m pytest -q backend/tests/test_sandbox_model_egress.py backend/tests/test_sandbox_runtime_executor.py backend/tests/test_remote_docker_sandbox_provider.py`。
- [x] 4.11 修复 PER_USER sibling slot 通过共享 fencing lease 收集 Conversation Workspace 文件；已确认 Runtime 结果的旁路共享收集失败不再改写为 UNKNOWN。验证：54 项聚焦测试、MySQL `test_mysql_workspace_manifest_accepts_authorized_sibling_slot_lease`、116 个工作区授权的 Remote Controller 双槽 E2E 均通过；真实模型路由修复后两个新 Conversation 均 SUCCEEDED，分别生成 READY Artifact 且用量账本有记录。
- [x] 4.12 执行 100 Conversation 确定性压力验收：100 个 Session 完成 120 个 Fake Runtime Run（20 个 Conversation 在同 Session 追加一轮）；另执行 100 Workspace/Session Runtime 请求、5 槽并发和 20 个 Session 续跑。两项测试均全部 SUCCEEDED，不向真实模型发送请求。
