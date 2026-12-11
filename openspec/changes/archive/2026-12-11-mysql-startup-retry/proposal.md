# Proposal

## Why

本地 Docker 重启时，已有容器的重启策略不会重新执行 Compose 的依赖健康等待。MySQL 尚未开始监听时，Approval Worker 创建连接池会立即失败；Docker 随后重启进程，产生重复 traceback。2026-11-29 的日志显示 MySQL 完成监听前发生错误 2003，之后容器自动恢复。

## What Changes

- 在共享 MySQL 连接池初始化时，对连接错误码 2002、2003 进行有限重试：最多尝试 12 次，相邻尝试间隔 1 秒。
- 临时错误重试时输出不含凭据的诊断信息；其他错误立即抛出，达到上限时抛出原异常，让现有容器重启策略继续生效。
- 增加回归测试和部署说明；静态运维状态原型位于 `docs/原型/MySQL启动连接恢复.html`，用于解释运维状态，不新增实际管理页面。

## Scope and Non-goals

本期只处理连接池初始化阶段的短暂连接失败；不改变连接池运行期重连、业务事务重试、迁移顺序、数据库配置、权限、租户边界或 Docker 重启策略。不自动修复账号、密码、网络及 schema 问题，不新增 API、表或界面。

## Capabilities

### New Capabilities

- `mysql-startup-resilience`：连接池初始化时的有限连接重试和失败边界。

### Modified Capabilities

无。

## Impact

影响 `backend/src/agent_platform/infrastructure/mysql_database.py` 及所有使用该连接池的 API、Worker 和对象 GC 启动；增加连接池测试、部署说明及独立运维原型。无数据迁移及接口变化。

## Acceptance Goals

- MySQL 在重试窗口内恢复后，启动成功且不输出启动 traceback。
- 认证或其他非临时错误立即失败；连续失败达到上限时抛出最后一次原异常。
- 原型展示正常、加载、空、错误、成功、只读与租户上下文，明确为静态演示且不连接真实服务。
