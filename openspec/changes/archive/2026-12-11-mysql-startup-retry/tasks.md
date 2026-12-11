# Tasks

## 1. 回归测试

- [x] 为连接池添加临时连接失败后成功测试；验证先失败、后成功及等待次数，先运行并确认现有实现失败。
- [x] 覆盖 12 次耗尽时原异常抛出、非 2002/2003 错误立即抛出，以及日志不含凭据。

## 2. 实现

- [x] 在共享连接池初始化处实现最多 12 次、间隔 1 秒的有限重试，非临时错误立即失败，中文注释说明边界。
- [x] 保持既有连接池选项、关闭行为、schema preflight 和 Compose 重启策略。

## 3. 原型与中文文档

- [x] 创建 `docs/原型/MySQL启动连接恢复.html`，使用演示数据展示启动、等待、成功、失败、空、只读和租户上下文；声明静态演示并支持键盘及窄屏。
- [x] 更新 `docs/Docker本地验证指南.md`：解释重启竞态、重试边界、日志排查命令及当前已验证和未验证范围。
- [x] 按原型实现与视觉/交互验收：此变更不新增实际 UI；已完成源码层面的状态、租户上下文、只读权限、窄屏断点检查，并移除容易误解为存在配置入口的文案。用户已在浏览器确认 `docs/原型/MySQL启动连接恢复.html` 的视觉呈现；原型明确为静态演示，不连接真实服务，也不能修改配置或执行操作。

## 4. 验证

- [x] `cd backend && python -m pytest tests/test_mysql_database.py tests/test_worker_compose.py -q` 全部通过，记录实际结果。
- [x] 使用 HTML parser 检查原型，脚本若存在则执行语法检查；`git diff --check` 无空白错误。
- [x] Docker 引擎冷启动验证：重启 Docker Desktop 后 MySQL、Backend、3 个 Run Worker、Approval Worker 和 Web 均恢复；Backend、3 个 Run Worker 和 Approval Worker 在 MySQL 未就绪时各遇到一次 2003，有限重试后启动成功；API 与健康检查恢复，无容器重启循环。

验证结果：`PYTHONPATH=../harness-engine/src .venv/bin/python -m pytest -p no:cacheprovider -q`：489 通过、86 跳过、1 条依赖弃用警告；本次 `python -m pytest tests/test_mysql_database.py tests/test_worker_compose.py -q`：10 通过；OpenSpec 严格校验、HTML parser、`git diff --check` 通过。原型无脚本且已由用户确认浏览器视觉呈现。2026-12-11 本地发布 Backend、3 个 Run Worker 和 Approval Worker 到同一过渡镜像；Backend `/api/health` 返回 200，Worker 内 MySQL `SELECT 1` 成功，已部署模块通过注入两次 2003 后恢复的重试行为验证。随后重启 Docker Desktop 验证真实冷启动：MySQL 健康、Backend/Web 健康、3 个 Run Worker 与 Approval Worker 均运行，Backend、3 个 Run Worker 和 Approval Worker 在 MySQL 就绪前分别记录一次错误码 2003 并在有限重试后完成启动，所有相关容器 RestartCount 为 0；`SELECT 1` 与 `/api/health` 均成功。停机过程中 Run Worker 曾记录一次心跳连接错误，重启后未重复。完整镜像构建因 Harness runtime 包下载无进展而停止，验证环境使用从现有 `:local` 镜像派生并复制当前连接池模块的过渡镜像。部署覆盖层：`deploy/control-plane/docker-compose.mysql-retry-override.yml`，再次运行 Compose 时需要包含该覆盖层，直到目标部署版本源码包含修复并完成构建。
