# Tasks

## 1. Lease safety

- [x] 1.1 更新 MySQL/InMemory 空宿主检查：当前 Run/Worker lease 存在时返回 RUNNING；单测及 MySQL 集成验证不抛错、不转 STOPPING。
- [x] 1.2 在复用宿主的 slot claim 异常路径释放当前 Run 部分 Workspace lease；ControlPlane 异常路径按 fence 清理，服务层与 MySQL 集成验证只释放同 Run 旧 Worker 的 lease。
- [x] 1.3 验证 prestart host lease 过期后 Worker reclaimer fencing、停止 Sandbox 并允许后续 Run 领取；MySQL 集成覆盖 reclaim/mark-stopped 后下一个 QUEUED Run 被 claim，部署库也已观察 Sandbox 停止及 lease 清零。
- [x] 1.4 将 Run submitter ID 传入 slot claim；单测及 MySQL 集成验证不同 Worker 为同一用户领取任务时共用个人并发 cap。
- [x] 1.5 修复 Docker `docker exec` Runtime 入口的 session leader 创建及 Run native-cache 环境传递；真实 Docker opt-in 验收 host/slot Runtime 2 项通过，模型出站和结果帧成功。
- [x] 1.6 修复 Remote Controller slot Runtime 的 Run native-cache 路径转发；Remote Docker Controller 真实 Docker opt-in 验收 1 项通过并返回成功结果帧。

## 2. Docs, prototype and verification

- [x] 2.1 更新 `docs/原型/用户级沙箱并发槽位.html` 描述预启动队列释放本次锁、不影响其他 Run；HTML parser 和脚本语法检查通过。
- [x] 2.2 更新中文文档记录队列恢复流程、owner/fencing 边界、已验证/未验证项和命令；文案与原型一致。
- [x] 2.3 聚焦后端 33 项测试、MySQL disposable 集成 5 项、直接 Docker host/slot Runtime opt-in 2 项、Remote Controller slot Runtime opt-in 1 项、OpenSpec strict、HTML/脚本检查和 `git diff --check` 通过；本地旧 host/Workspace lease 已回收，QUEUED Run 数归零。原有 Run 进入 FAILED/UNKNOWN 终态，未自动重放。
