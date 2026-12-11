# Design

## 功能设计与边界

连接池构造时仅捕获 MySQL Connector 错误码 2002、2003；第 1 次立即尝试，失败后每次等待 1 秒，最多总计 12 次。成功后沿用既有连接池生命周期；其他错误及第 12 次失败直接抛出原异常。该等待不重试业务事务，避免重复执行有副作用的操作。密码等连接参数不进入日志。仅在启动时输出简短重试信息；程序终止与 Docker 重启行为保持不变。

```mermaid
flowchart LR
  C[Compose] --> M[(MySQL)]
  C --> B[Bootstrap]
  B --> W[API / Worker / GC]
  W --> P[共享连接池]
  P -->|启动连接| M
```

```mermaid
sequenceDiagram
  participant W as Worker/API
  participant P as 连接池
  participant M as MySQL
  W->>P: 创建连接池
  loop 最多 12 次
    P->>M: 连接
    alt 错误码 2002 或 2003 且未到上限
      P->>P: 记录无凭据提示并等待 1 秒
    else 成功
      P-->>W: 返回连接池
    else 其他错误或耗尽
      P-->>W: 抛出原异常
    end
  end
```

## 数据模型、API 与状态

无新增或修改表、字段、索引、迁移和 API。重试计数仅存进程内，不持久化；运维状态为启动中、等待连接、已连接、启动失败。静态原型 `docs/原型/MySQL启动连接恢复.html` 用演示数据展示这些状态，不对应新增实际页面或配置接口。

## 权限、凭据和租户边界

连接池使用现有数据库账户和进程环境变量；日志不输出密码、连接配置或凭据。数据库连接属于进程级设施，不改变现有平台与租户隔离。运维原型中的租户与权限为示意，不访问服务。

## 异常、重试与幂等

仅启动建连失败 2002/2003 重试；认证失败和其他错误立即失败，超限后保留原异常。建立连接不执行业务写入；schema preflight 与迁移仍遵循原有只读检查和显式迁移规则。Compose 首次创建等待 MySQL healthy 与 bootstrap 完成；Docker 对已有容器的自动重启不重放该等待，应用有限等待处理该窗口。

## 可观测性

每次等待记录安全的错误类别、尝试次数和等待时间，不记录 DSN 或凭据；重试耗尽后由原异常及现有进程状态暴露失败。运维人员可按部署指南查看容器状态、时间戳日志和 MySQL 健康状态。

## 迁移与回滚

无需数据迁移。重建并替换 API/Worker 镜像后生效；回滚到上一镜像即可恢复原启动行为，不变更持久数据。部署时应避免中断正在执行的任务。

## 验证与未验证

已观察：Worker 与 MySQL 位于同一网络，MySQL healthy，Worker 内 `SELECT 1` 成功；历史启动错误早于 MySQL ready。已验证：连接拒绝后恢复、耗尽重抛、非临时错误快速失败、日志不含测试密码及连接池正常生命周期；完整后端测试 489 通过、86 跳过。2026-12-11 定向回归测试 10 项通过，并使用过渡覆盖层将 Backend、3 个 Run Worker 和 Approval Worker 更新到同一镜像；Backend `/api/health` 返回 200，Worker 内 MySQL `SELECT 1` 成功，实际部署模块在注入两次 2003 后第三次成功。之后重启 Docker Desktop 完成真实冷启动验证：MySQL 健康、Backend/Web 健康、3 个 Run Worker 和 Approval Worker 均运行；Backend、3 个 Run Worker 和 Approval Worker 在 MySQL 就绪前各记录一次 2003，随后有限重试启动成功，相关容器 RestartCount 均为 0，`SELECT 1` 与 `/api/health` 成功。停机期间 Run Worker 出现一次心跳连接错误，冷启动完成后未重复。完整镜像构建因 Harness runtime 包下载长时间无进展而停止，验证环境改用从现有 `:local` 镜像派生、仅替换连接池模块的过渡镜像。用户已确认原型浏览器视觉呈现。过渡覆盖层为 `deploy/control-plane/docker-compose.mysql-retry-override.yml`，覆盖 Backend 和 Worker 镜像，并为 Run Worker/Approval Worker 给予 10 分钟停止宽限期；后续使用原 Compose 时需同时使用该覆盖层，或在目标部署源码包含修复后重新构建。

```bash
cd backend && python -m pytest tests/test_mysql_database.py tests/test_worker_compose.py -q
python -c 'from html.parser import HTMLParser; from pathlib import Path; HTMLParser().feed(Path("docs/原型/MySQL启动连接恢复.html").read_text())'
git diff --check
```
