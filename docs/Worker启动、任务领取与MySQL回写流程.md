# Worker 启动、任务领取与 MySQL 回写流程

状态：与当前代码实现同步的交接说明
更新时间：2026-11-29
适用范围：MySQL 模式下的 Run Worker；Approval Worker 只在文末说明差异。

本文回答三个问题：Worker 怎么启动、怎么从 MySQL 领取任务、Runtime 执行后怎么写回 MySQL。生产实现仍以 `backend/src/agent_platform/workers/run_worker.py` 为唯一入口，本文的代码块是关键逻辑的可复制参考，不是第二个生产 Worker。

## 1. 一句话结论

```text
API 原子写入 USER Message + RunSnapshot + QUEUED Run
  → Run Worker 进程启动并写 ACTIVE 心跳
  → MySQL 平台级 claim：锁定一条 QUEUED Run，生成租约和 fencing_token
  → Worker 恢复租户身份，读取并校验用户消息对象
  → STARTING → RUNNING，按固定 RunSnapshot 调用 RuntimeAdapter/Harness
  → heartbeat 续租；取消或租约失效时停止 Runtime 并围栏
  → 对象存储保存正文，MySQL 事务写 Run 终态 + Trace + Usage + ASSISTANT 索引
```

Worker 不在 API 请求线程中启动模型、Harness 或 MCP；API 只负责授权、固化快照、保存消息并返回 `run_id`。

## 2. 进程和组件边界

```mermaid
flowchart LR
    UI[工作台] --> API[FastAPI API]
    API --> APP[ControlPlaneService]
    APP --> DB[(MySQL)]
    APP --> OBJ[(租户对象存储)]
    DB --> W[Run Worker]
    W --> DB
    W --> OBJ
    W --> RA[RuntimeAdapter]
    RA --> H[DeepSeek Harness / Fake]
    H --> MCP[MCP Stdio]
    MCP --> EXT[外部工具服务]
```

| 组件 | 做什么 | 不做什么 |
|---|---|---|
| API/Application | 身份、租户授权、员工和模型版本解析；在事务中入队 | 不在请求线程运行 Runtime |
| MySQL | Run/Session/Message 索引、租约、状态、Trace、Usage、对象引用 | 不保存消息正文、完整模型结果或密钥明文 |
| Run Worker | claim、读取输入、运行固定快照、续租、终态回写 | 不修改员工版本、不扩大 Tool allowlist |
| RuntimeAdapter/Harness | 执行 Agent Loop，返回事件、正文、Usage、opaque Runtime 引用 | 不决定平台租户权限 |
| ObjectStore | 保存用户消息、运行结果和工具正文 | 不成为状态机的事实来源 |
| Approval Worker | 只消费已批准的 WRITE 工具动作 | 不替用户审批、不重试 UNKNOWN 写操作 |

## 3. Worker 怎么启动

### 3.1 Docker Compose 启动

`deploy/control-plane/docker-compose.yml` 中的服务顺序是：

1. `mysql` 健康检查通过。
2. `bootstrap` 执行 `agent-platform-migration apply` 和 `agent-platform-seed-fake-identity`，正常退出。
3. `worker`、`backend`、`approval-worker` 和 `web` 才能启动；Run Worker 不暴露 HTTP 端口。

```bash
cd /Users/liulisheng/IdeaProjects/git/agentDemo
docker compose --env-file deploy/control-plane/.env \
  -f deploy/control-plane/docker-compose.yml up -d --build

docker compose -f deploy/control-plane/docker-compose.yml logs -f worker
```

Compose 使用后端同一镜像，但命令不同：

```yaml
worker:
  command: ["agent-platform-run-worker"]
approval-worker:
  command: ["agent-platform-approval-worker"]
```

### 3.2 console script 入口

`backend/pyproject.toml` 把命令映射到：

```toml
[project.scripts]
agent-platform-run-worker = "agent_platform.workers.run_worker:main"
agent-platform-approval-worker = "agent_platform.workers.approval_worker:main"
```

`RunWorker.main()` 的启动顺序如下：

```python
# 生产入口位置：backend/src/agent_platform/workers/run_worker.py
async def start_worker():
    app = create_app_from_environment()       # 建立 MySQL、对象存储、RuntimeAdapter
    worker = RunWorker(
        platform_id,
        worker_id,
        control_plane.persistence,
        control_plane,
        control_plane.object_store,
        lease_seconds=lease_seconds,
        heartbeat_interval_seconds=heartbeat_interval,
        poll_interval_seconds=poll_seconds,
        engine_names=engine_names,
    )

    async with app.router.lifespan_context(app):  # 打开连接池等生命周期资源
        await worker.run_forever(stop_event)      # SIGTERM/SIGINT 只停止领取新任务
```

启动前会拒绝以下情况：

- `AGENT_PLATFORM_MODE` 不是 `mysql`；
- 缺少 `AGENT_PLATFORM_ID`；
- MySQL migration 未达到当前 schema 版本；
- `control_plane.persistence` 或 `object_store` 未装配；
- Worker 注册的 EngineProvider 与 `AGENT_PLATFORM_WORKER_ENGINE_NAMES` 不匹配。

### 3.3 关键环境变量

| 变量 | 默认值 | 作用 |
|---|---:|---|
| `AGENT_PLATFORM_MODE` | 无默认 | 必须为 `mysql` |
| `AGENT_PLATFORM_ID` | 无默认 | 平台标识；Worker claim 的平台范围 |
| `AGENT_PLATFORM_WORKER_ID` | 主机名 | Worker 进程标识；写入 `runs.worker_id` |
| `AGENT_PLATFORM_RUNTIME_ENGINE` | `deepseek` | API 与 Worker 使用的 Runtime 类型 |
| `AGENT_PLATFORM_WORKER_ENGINE_NAMES` | 当前 Runtime Engine | Worker 可领取的 Engine 白名单，逗号分隔 |
| `AGENT_PLATFORM_WORKER_LEASE_SECONDS` | `30` | Run 和 Session lease 时长 |
| `AGENT_PLATFORM_WORKER_HEARTBEAT_SECONDS` | `10` | Worker 心跳和 Run 续租周期配置 |
| `AGENT_PLATFORM_WORKER_POLL_SECONDS` | `1` | 队列为空时的轮询等待 |
| `AGENT_PLATFORM_WORKER_CANCEL_GRACE_SECONDS` | `10` | 等待 Runtime 确认取消的宽限时间 |
| `MYSQL_HOST/PORT/DATABASE/USER/PASSWORD` | 无默认 | MySQL 连接配置 |
| `AGENT_PLATFORM_MODEL_SECRET_*` | 无默认 | 仅注入 Worker 的模型 SecretRef 映射，不进入 API/Web |

`lease_seconds` 要大于心跳间隔；当前代码还要求租约至少 3 秒。生产部署应让 `worker_id` 稳定且唯一，避免多个进程共享同一身份。

## 4. 任务从哪里来：API 入队

Conversation turn 的 API 事务在 `MySqlExecutionRepository.submit_conversation_turn()` 中完成：

1. 校验当前身份属于目标租户、Conversation、AgentBinding 和 Session。
2. 校验用户正文的 `content_ref`、`content_sha256`、`byte_length`。
3. 插入 `runs`，状态固定为 `QUEUED`，保存不可变 `snapshot_json` 和幂等键。
4. 首次请求插入 `messages` 的 `USER/COMPLETE` 索引，并推进 `sessions.last_message_sequence`。
5. 任一写入失败都回滚，避免出现“有 Run 没消息”或“有消息没 Run”。
6. API 返回 `202` 和 `run_id`；同一幂等键重试返回原 Run，不启动第二次 Runtime。

```mermaid
sequenceDiagram
    participant U as 用户/工作台
    participant A as FastAPI API
    participant D as MySQL
    participant O as ObjectStore
    participant W as Run Worker

    U->>A: POST /conversations/{id}/turns
    A->>O: 保存 USER 正文，得到 content_ref + SHA-256
    A->>D: 事务：USER Message + RunSnapshot + QUEUED Run
    D-->>A: 提交成功
    A-->>U: 202 {run_id}
    W->>D: claim_next_queued_run()
```

## 5. 怎么领取任务

### 5.1 平台级 claim，租户级继续操作

Worker 调用：

```python
claim = repository.claim_next_queued_run(
    platform_id,
    worker_id,
    lease_seconds=30,
    engine_names=("deepseek_harness",),
)
```

这是唯一一个平台范围查询，因为 Worker 是受信服务身份。返回值 `RunClaim` 携带：

```python
@dataclass(frozen=True, slots=True)
class RunClaim:
    platform_id: str
    tenant_id: str
    run_id: str
    worker_id: str
    fencing_token: int
```

返回后，Worker 立即构造 `auth_source="worker"` 的 `IdentityContext`。后续 `get_run`、`get_session`、`get_run_input_ref`、heartbeat、Trace 和终态写入都必须带这个 `tenant_id`，不能继续使用无租户的查询。

### 5.2 MySQL claim 的原子步骤

`MySqlExecutionRepository.claim_next_queued_run()` 在 `READ COMMITTED` 事务中执行：

```sql
-- 第一步：先收敛已经过期的 STARTING/RUNNING/CANCELLING。
SELECT r.tenant_id, r.run_id, r.session_id, r.fencing_token
FROM runs r
JOIN sessions s
  ON s.platform_id = r.platform_id
 AND s.tenant_id = r.tenant_id
 AND s.session_id = r.session_id
WHERE r.platform_id = %s
  AND r.state IN ('STARTING', 'RUNNING', 'CANCELLING')
  AND r.lease_expires_at <= CURRENT_TIMESTAMP(6)
ORDER BY r.lease_expires_at, r.run_id
LIMIT 1
FOR UPDATE SKIP LOCKED;

-- 找到过期任务时：只写 UNKNOWN，不重新排回 QUEUED。
UPDATE runs
SET state = 'UNKNOWN',
    error_code = 'RUN_LEASE_EXPIRED_RESULT_UNKNOWN',
    worker_id = NULL,
    lease_expires_at = NULL,
    fencing_token = fencing_token + 1,
    finished_at = CURRENT_TIMESTAMP(6)
WHERE platform_id = %s AND tenant_id = %s AND run_id = %s
  AND state IN ('STARTING', 'RUNNING', 'CANCELLING')
  AND fencing_token = %s
  AND lease_expires_at <= CURRENT_TIMESTAMP(6);
```

如果本轮没有过期任务，才领取新任务：

```sql
SELECT r.tenant_id, r.run_id, r.session_id, r.fencing_token
FROM runs r
JOIN sessions s
  ON s.platform_id = r.platform_id
 AND s.tenant_id = r.tenant_id
 AND s.session_id = r.session_id
LEFT JOIN session_runtime_leases l
  ON l.platform_id = r.platform_id
 AND l.tenant_id = r.tenant_id
 AND l.session_id = r.session_id
WHERE r.platform_id = %s
  AND r.state = 'QUEUED'
  AND s.status = 'ACTIVE'
  AND l.session_id IS NULL
ORDER BY r.created_at, r.run_id
LIMIT 1
FOR UPDATE SKIP LOCKED;
```

锁住候选行后，仓储在同一事务中：

1. 在 `session_runtime_leases` 插入 `ACTIVE` Session Home lease；插入失败说明该 Session 正被其他 Run 使用。
2. `runs.state` 从 `QUEUED` 改为 `STARTING`。
3. 写入 `worker_id`、`lease_expires_at`，并把 `fencing_token` 加 1。
4. 提交事务后返回 `RunClaim`；失败则删除本事务创建的 Session lease 并返回空。

`FOR UPDATE SKIP LOCKED` 保证多个 Worker 不会互相等待同一行；Session lease 进一步保证同一个 Harness Session Home 同时只有一个活动 Run。

### 5.3 STARTING 到 RUNNING

拿到 claim 后，Worker 会读取 Run、Session 和用户消息对象。输入校验失败时不调用 Runtime：

```python
def read_and_start(repository, object_store, identity, claim):
    """读取并校验输入，然后尝试把 STARTING CAS 到 RUNNING。"""
    reference = repository.get_run_input_ref(identity, claim.run_id)
    content = object_store.read(
        reference.content_ref,
        identity.platform_id,
        identity.tenant_id,
    )
    if len(content) != reference.byte_length:
        raise DomainError("RUN_INPUT_LENGTH_MISMATCH", "Run 输入消息字节数与索引不匹配")
    if sha256(content).hexdigest() != reference.content_sha256:
        raise DomainError("RUN_INPUT_DIGEST_MISMATCH", "Run 输入消息摘要与索引不匹配")
    prompt = content.decode("utf-8")

    if not repository.start_claimed_run(
        identity, claim.run_id, claim.worker_id, claim.fencing_token
    ):
        # 提交者可能在这段窗口请求了取消；读取当前状态并安全收敛。
        return None
    return prompt
```

`start_claimed_run()` 使用 `worker_id + fencing_token + lease_expires_at > NOW()` 做 CAS，只有当前 claim 持有者能把 `STARTING` 改成 `RUNNING`。

## 6. 执行期间如何续租和处理取消

`RunWorker.run_once()` 为 Runtime 执行任务和 heartbeat 各启动一个 asyncio task：

```python
execution_task = asyncio.create_task(
    asyncio.to_thread(
        control_plane.execute_claimed_run,
        identity,
        run,
        session,
        prompt,
        worker_id=claim.worker_id,
        fencing_token=claim.fencing_token,
    )
)
heartbeat_task = asyncio.create_task(
    maintain_lease(execution_task, claim, session)
)
```

heartbeat 每次调用 `repository.heartbeat()`，同时更新：

- `runs.lease_expires_at`；
- `session_runtime_leases.lease_expires_at`；
- `runtime_worker_heartbeats` 中该平台/Worker/Engine 的存活时间。

SQL 更新必须匹配当前 `worker_id`、`fencing_token`、活动状态和未来的租约时间。返回 0 行即表示 lease 已丢失，Worker 立即：

1. `mark_unknown()`，将 Run 围栏为 `UNKNOWN` 并递增 fencing token；
2. 尽力调用 Runtime `cancel()`；
3. 取消本地执行 task；
4. 关闭 Harness/MCP 资源；
5. 不再提交迟到的结果。

用户请求取消时：

```text
QUEUED                  → CANCELLED
STARTING/RUNNING        → CANCELLING → CANCELLED（Runtime 确认停止）
CANCELLING              → UNKNOWN（无法证明远端已停止）
```

不能确认远端停止时必须使用 `UNKNOWN`，不能把它伪装成 `CANCELLED`。

## 7. 怎么写回 MySQL

### 7.1 正常成功路径

`ControlPlaneService.execute_claimed_run()` 使用 Run 创建时保存的 `RunSnapshot` 解析员工、Skill、Tool、ExecutionProfile 和 ModelRoute，不读取后续发布的新版本。Runtime 返回后：

1. 结果正文编码为 UTF-8，写入对象存储；得到 `result_ref`。
2. 生成 `RuntimeReference`，保存 Harness Session/Result 的 opaque 引用。
3. 把 Runtime 事件转换为 TraceSpan，把 Usage 放入 UsageRecord。
4. 调用 `complete_run_with_assistant_message()`（或兼容的 `complete_run()`）。

仓储在**一个 MySQL 事务**里执行：

```sql
UPDATE runs
SET state = %s,
    error_code = %s,
    result_ref = %s,
    runtime_session_ref = %s,
    runtime_result_ref = %s,
    lease_expires_at = NULL,
    finished_at = CURRENT_TIMESTAMP(6)
WHERE platform_id = %s AND tenant_id = %s AND run_id = %s
  AND state IN ('RUNNING', 'CANCELLING')
  AND fencing_token = %s;
```

只有 `rowcount = 1` 才继续写后续索引：

- `messages` 插入 `ASSISTANT/COMPLETE`，`content_ref` 指向结果对象，`message_id = run_id` 保证同 Run 重入幂等；
- 更新 `sessions.last_message_sequence`；
- 更新对应 Conversation 的 `updated_at`；
- `platform_trace_spans` 插入 Trace；
- `usage_ledger` 插入模型用量；
- 删除当前 `session_runtime_leases` 的 `ACTIVE` 行。

如果 fencing 条件不匹配，仓储返回 `False`，迟到 Worker 不得覆盖数据库；如果事务中途失败，事务回滚，Worker 将结果标记为 `UNKNOWN`，等待人工对账或新 Session。

### 7.2 失败和未知结果

```mermaid
flowchart TD
    A[Runtime 前校验] -->|配置/输入/资源失败| F[FAILED]
    A -->|通过| B[Runtime 出站]
    B -->|可信成功| S[SUCCEEDED + 结果对象 + ASSISTANT]
    B -->|可信业务失败| E[FAILED]
    B -->|异常/超时/租约丢失| U[UNKNOWN + fencing 递增]
    C[取消请求] -->|Runtime 确认停止| C1[CANCELLED]
    C -->|无法确认停止| U
```

| 场景 | Run 状态 | 是否自动重试 |
|---|---|---|
| 消息对象缺失、SHA/长度不匹配 | `FAILED` | 否，修复输入后重新提交 |
| Profile/Model/Capability 配置错误且尚未出站 | `FAILED` | 否 |
| Runtime 返回确定成功 | `SUCCEEDED` | 否 |
| Runtime 返回确定业务失败 | `FAILED` | 否 |
| Runtime 已出站但异常、超时或结果持久化失败 | `UNKNOWN` | 否 |
| lease 过期的旧 Run | `UNKNOWN` | 否；Session Home 进入 `QUARANTINED` |
| 用户取消且 Runtime 确认停止 | `CANCELLED` | 否 |

`UNKNOWN` 的核心含义是“远端是否执行完成无法证明”。任何重新发送都可能产生第二次模型调用或外部写操作，因此不能把 `UNKNOWN` 重新放进 `QUEUED`。

## 8. 数据模型和权限边界

### 8.1 关键表

| 表 | Worker 读写字段 | 作用 |
|---|---|---|
| `runs` | `state`、`worker_id`、`fencing_token`、`lease_expires_at`、`result_ref`、`runtime_*`、`error_code` | Run 状态、租约和结果索引；主键含 `platform_id + tenant_id + run_id` |
| `sessions` | `status`、`engine_name`、`engine_session_id`、`last_message_sequence` | 固定 Session 和同一 Harness Home 的串行边界 |
| `session_runtime_leases` | `run_id`、`worker_id`、`fencing_token`、`state` | 同一 Session Home 的独占 lease；未知结果时 `QUARANTINED` |
| `messages` | `role`、`status`、`content_ref`、`content_sha256`、`byte_length`、`run_id` | 只保存消息正文的租户对象引用和元数据 |
| `platform_trace_spans` | `run_id`、`sequence_no`、`attributes_json` | 可观测阶段和工具事件 |
| `usage_ledger` | `run_id`、提交者、Token 和费用 | 用量归属和计费审计 |
| `runtime_worker_heartbeats` | `worker_id`、`engine_name`、`status`、`heartbeat_at` | 工作池健康度和排队监控 |

### 8.2 租户和凭据

- 平台级 claim 是受信 Worker 的特权；claim 返回 `tenant_id` 后，所有读取和写入恢复租户条件。
- `IdentityContext.auth_source` 必须是 `worker`；Worker 不能伪造用户角色，只能使用保存于 Run 的提交者 ID 做模型授权主体映射。
- MySQL 只保存 `SecretRef`、摘要和 opaque 引用；模型密钥和 MCP 密钥只在 Worker 出站时解析，不能进入 API 响应、Trace、日志或对象正文。
- ObjectStore 的 `read/write` 同时接收 `platform_id + tenant_id`，跨租户对象引用直接拒绝。

## 9. 参考代码：最小消费循环

下面代码展示当前生产路径的核心契约，省略模型测试轮换、思考链清理、审批预览和详细取消分支。生产代码请调用现有 `RunWorker`，不要复制一个新入口。

```python
"""与当前 RunWorker 契约一致的最小消费循环示例。"""

from __future__ import annotations

import asyncio
import hashlib

from agent_platform.domain.common import DomainError
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.identity import IdentityContext


class WorkerFlowExample:
    """演示 claim、输入校验、Runtime 调用和 fencing 回写的最小流程。"""

    def __init__(self, platform_id, worker_id, repository, control_plane, object_store):
        self.platform_id = platform_id
        self.worker_id = worker_id
        self.repository = repository
        self.control_plane = control_plane
        self.object_store = object_store

    async def run_once(self) -> bool:
        """消费一条任务；没有任务时返回 False。"""
        claim = self.repository.claim_next_queued_run(
            self.platform_id,
            self.worker_id,
            lease_seconds=30,
            engine_names=("deepseek_harness",),
        )
        if claim is None:
            return False

        identity = IdentityContext(
            platform_id=claim.platform_id,
            tenant_id=claim.tenant_id,
            user_id=claim.worker_id,
            roles=frozenset(),
            auth_source="worker",
        )
        run = self.repository.get_run(identity, claim.run_id)
        session = self.repository.get_session(identity, run.session_id)

        prompt = None
        input_error = None
        try:
            ref = self.repository.get_run_input_ref(identity, claim.run_id)
            content = self.object_store.read(
                ref.content_ref, identity.platform_id, identity.tenant_id
            )
            if len(content) != ref.byte_length:
                raise DomainError("RUN_INPUT_LENGTH_MISMATCH", "输入长度不匹配")
            if hashlib.sha256(content).hexdigest() != ref.content_sha256:
                raise DomainError("RUN_INPUT_DIGEST_MISMATCH", "输入摘要不匹配")
            prompt = content.decode("utf-8")
            if not prompt.strip():
                raise DomainError("RUN_INPUT_MISSING", "输入不能为空")
        except (DomainError, UnicodeDecodeError) as error:
            input_error = (
                error.code if isinstance(error, DomainError) else "RUN_INPUT_INVALID_UTF8"
            )

        if not self.repository.start_claimed_run(
            identity, claim.run_id, claim.worker_id, claim.fencing_token
        ):
            return True

        if input_error is not None or prompt is None:
            run.status = RuntimeStatus.FAILED
            run.error_category = input_error or "RUN_INPUT_MISSING"
            self.repository.complete_run(
                identity, run, claim.fencing_token, (), None
            )
            return True

        run.status = RuntimeStatus.RUNNING
        execution = asyncio.create_task(
            asyncio.to_thread(
                self.control_plane.execute_claimed_run,
                identity,
                run,
                session,
                prompt,
                worker_id=claim.worker_id,
                fencing_token=claim.fencing_token,
            )
        )
        try:
            await execution
        except Exception:
            # 出站后无法判断远端是否执行，必须阻止旧结果覆盖。
            self.repository.mark_unknown(
                identity, claim.run_id, claim.fencing_token
            )
        return True


async def main_loop(worker: WorkerFlowExample, stop: asyncio.Event) -> None:
    """队列为空时等待；收到 SIGTERM 后停止领取新任务。"""
    while not stop.is_set():
        if await worker.run_once():
            continue
        try:
            await asyncio.wait_for(stop.wait(), timeout=1.0)
        except TimeoutError:
            pass
```

生产实现相对这个示例增加了：

- `heartbeat` task：续 Run 和 Session lease；
- `CANCELLING` 处理和 Runtime `cancel()`；
- 结果对象上传、Trace/Usage 采集和助手消息索引；
- lease 丢失时 `UNKNOWN + Session QUARANTINED`；
- EngineProvider 过滤、模型测试轮换和思考链保留任务。

## 10. 观测和排障

### 10.1 日志和数据库检查

日志只记录稳定错误类别和引用，不记录 prompt、工具参数、模型密钥或异常正文。排查顺序：

```sql
-- 查看队列与状态
SELECT state, COUNT(*) AS total
FROM runs
WHERE platform_id = 'plt-local' AND tenant_id = 'tenant-a'
GROUP BY state;

-- 查看某个 Run 的 claim/lease
SELECT run_id, state, worker_id, fencing_token,
       lease_expires_at, started_at, finished_at, error_code
FROM runs
WHERE platform_id = 'plt-local'
  AND tenant_id = 'tenant-a'
  AND run_id = '替换为真实 Run ID';

-- 查看 Worker 是否仍存活
SELECT worker_id, engine_name, status, heartbeat_at
FROM runtime_worker_heartbeats
WHERE platform_id = 'plt-local'
ORDER BY heartbeat_at DESC;
```

### 10.2 常见现象

| 现象 | 先看什么 | 正常解释 |
|---|---|---|
| Run 一直 `QUEUED` | `runtime_worker_heartbeats`、Engine 过滤 | Worker 未启动、心跳过期或 Engine 白名单不匹配 |
| Run 变 `UNKNOWN` | `error_code`、Session lease | 远端结果不可证明；不会自动重试 |
| Run `FAILED` 且未调用模型 | `error_code`、对象引用摘要 | 出站前输入/配置/权限校验失败 |
| 成功但消息正文读不到 | `messages.content_ref`、对象存储和租户条件 | MySQL 只有索引，正文不在数据库 |
| 新 Worker 无法领取旧 Session | `session_runtime_leases.state` | 旧结果未知，Session 被隔离，需要人工对账或新 Session |

## 11. 已验证项、未验证项和验收标准

### 已验证项

- `pyproject.toml` 的 console script 与 Compose `command` 对应 `RunWorker.main()`。
- MySQL claim 使用 `READ COMMITTED + FOR UPDATE SKIP LOCKED`，按 `created_at, run_id` 稳定排序。
- Run lease、Session Home lease、heartbeat、fencing 和 UNKNOWN 隔离均有后端契约测试。
- 成功终态会把 Run、Trace、Usage 和 `ASSISTANT` 消息索引放在同一终态事务；正文通过对象引用读取。
- `AGENT_PLATFORM_WORKER_ENGINE_NAMES` 可限制 Worker 领取的 EngineProvider。

### 未验证项

- 真实 DeepSeek 云端模型的推理质量、生产 Secret Manager 和生产网络策略。
- 多副本 Worker 在生产 Kubernetes 环境下的调度、节点故障和跨可用区时钟偏差。
- 真实外部写操作断连后的人工对账流程；代码只保证进入 `UNKNOWN`，不假设远端未执行。

### 验证命令

```bash
# Python 语法和静态差异
python -m compileall backend/src/agent_platform/workers/run_worker.py \
  backend/src/agent_platform/infrastructure/mysql_execution.py \
  backend/src/agent_platform/application/control_plane.py
git diff --check

# Worker 与仓储契约（在 backend 虚拟环境中）
cd backend
python -m pytest tests/test_run_worker.py tests/test_run_worker_repository_contract.py -q

# Compose 配置展开
cd /Users/liulisheng/IdeaProjects/git/agentDemo
docker compose -f deploy/control-plane/docker-compose.yml config --quiet
```

### 验收标准

1. Compose `bootstrap` 成功后，`worker` 进程能启动并写 `ACTIVE` 心跳。
2. 两个并发 Worker 领取同一队列时只有一个得到有效 `RunClaim`；另一个不会执行 Runtime。
3. 任务状态按 `QUEUED → STARTING → RUNNING → SUCCEEDED/FAILED/CANCELLED/UNKNOWN` 收敛。
4. 旧 fencing token 的终态、Trace、Usage 和助手消息写入全部被拒绝。
5. 成功 Run 能从 `messages.content_ref` 和 `runs.result_ref` 恢复正文；跨租户读取失败。
6. 任何 `UNKNOWN` 不会重新进入 `QUEUED`，Session Home 会被隔离。

## 12. 相关代码入口

- Worker 主循环和 CLI：`backend/src/agent_platform/workers/run_worker.py`
- Approval Worker：`backend/src/agent_platform/workers/approval_worker.py`
- Run/Session/Message/lease MySQL：`backend/src/agent_platform/infrastructure/mysql_execution.py`
- Runtime 执行和结果上传：`backend/src/agent_platform/application/control_plane.py`
- 执行仓储端口：`backend/src/agent_platform/ports/execution_repository.py`
- Compose 启动配置：`deploy/control-plane/docker-compose.yml`
- Run、Message、Session lease schema：`docs/migrations/V001__core_schema.sql`、`V002__conversation_messages.sql`、`V007__session_runtime_leases.sql`
- Worker 健康心跳 schema：`docs/migrations/V014__runtime_worker_heartbeats.sql`

## 13. 提示词如何获取并传给大模型

### 13.1 提示词的来源

用户在工作台提交的文本不是直接从 MySQL 的 `runs` 行读取，而是按下面路径传递：

```text
用户输入 prompt
  → API 校验并写入租户 ObjectStore
  → messages.content_ref + content_sha256 + byte_length
  → 同事务写入 QUEUED Run 和固定 RunSnapshot
  → Worker claim 后按 tenant_id 读取 Message 对象
  → 校验长度、SHA-256、UTF-8
  → execute_claimed_run(..., prompt)
```

MySQL 的 `messages` 表只保存正文对象引用、摘要和长度；正文不会以明文放入 `runs` 或 Trace。

### 13.2 Worker 读取提示词

生产代码是 `RunWorker._read_prompt()`：

```python
reference = repository.get_run_input_ref(identity, run_id)
content = object_store.read(
    reference.content_ref,
    identity.platform_id,
    identity.tenant_id,
)

if len(content) != reference.byte_length:
    raise DomainError("RUN_INPUT_LENGTH_MISMATCH", "消息长度不匹配")

if not hmac.compare_digest(
    hashlib.sha256(content).hexdigest(),
    reference.content_sha256,
):
    raise DomainError("RUN_INPUT_DIGEST_MISMATCH", "消息摘要不匹配")

prompt = content.decode("utf-8")
if not prompt.strip():
    raise DomainError("RUN_INPUT_MISSING", "提示词不能为空")
```

注意：这个读取操作必须使用 claim 返回的 `platform_id + tenant_id`，不能让客户端传入对象路径或租户标识。输入校验失败发生在 Runtime 出站前，Run 写为 `FAILED`，不会调用模型。

### 13.3 平台如何组装模型输入

Worker 调用 `ControlPlaneService.execute_claimed_run()` 后，平台按创建 Run 时固定的快照解析员工资源，然后在 `_build_runtime_request()` 组装 `RuntimeRequest`：

```python
runtime_request = RuntimeRequest(
    run_id=run.run_id,
    session_ref=session.runtime_session_ref,
    harness_home_ref=session.harness_home_ref,
    prompt=prompt,                              # 用户本轮输入
    system_prompt=resolved_agent.system_prompt, # 员工系统指令
    skill_instructions=resolved_agent.skill_instructions,
    skill_file_packages=resolved_agent.skill_file_packages,
    employee_context=RuntimeEmployeeContext(
        employee_id=run.snapshot.employee_id,
        employee_version=run.snapshot.employee_version,
        system_prompt=resolved_agent.system_prompt,
        skill_refs=run.snapshot.skill_version_refs,
        skill_instructions=resolved_agent.skill_instructions,
        skill_files=resolved_agent.skill_file_contents,
        model_route_id=run.snapshot.model_route_id,
        model_alias=run.snapshot.model_alias,
    ),
    tool_definitions=resolved_agent.tool_definitions,
    mcp_servers=resolved_agent.mcp_servers,
    model_route_snapshot=run.snapshot.model_route_snapshot,
    runtime_options=run.snapshot.runtime_options,
)
```

这些字段分别代表：

| 字段 | 送给模型/Runtime 的内容 |
|---|---|
| `prompt` | 用户本轮问题或任务正文 |
| `system_prompt` | 员工版本固定的系统指令 |
| `skill_instructions` | 已发布 Skill 的固定指令顺序 |
| `skill_file_packages` | Skill 文件包的正文和摘要 |
| `tool_definitions` | 本次 Run 允许模型看到的工具名、描述和 JSON Schema |
| `mcp_servers` | 本次 Run 的 MCP Profile、工具 allowlist 和 Schema 摘要 |
| `model_route_snapshot` | 创建 Run 时固定的 Provider、模型、Endpoint 和参数 |
| `runtime_options` | 推理强度、最大输出 Token 等平台策略 |

因此，模型拿到的不是“当前员工最新配置”，而是 `RunSnapshot` 对应的员工版本、Skill 版本、ToolVersion、MCP Profile 和 ModelRoute。

### 13.4 RuntimeAdapter 如何交给 Harness

`HarnessRuntimeAdapter._engine_request()` 把平台对象转换为 Harness Engine 对象。需要注意：`mcp_servers` 不属于 Harness `EngineRequest` 字段；`HarnessRuntimeAdapter.run()` 会把原始 `RuntimeRequest` 同时传给 `engine_factory(engine_request, request)`，由 `backend/src/agent_platform/api/app.py:create_engine()` 根据 `request.mcp_servers` 创建 MCP Proxy 启动配置。

平台工具和模型字段的转换形态如下：

```python
engine_request = EngineRequest(
    prompt=request.prompt,
    session_id=session_ref,
    harness_home_ref=request.harness_home_ref,
    run_id=request.run_id,
    employee_context=EmployeeContext(...),
    tool_definitions=tuple(
        EngineToolDefinition(
            tool_id=item.tool_id,
            tool_version=item.tool_version,
            name=item.name,
            description=item.description,
            input_schema=item.input_schema,
            risk_level=item.risk_level,
            remote_tool_name=item.remote_tool_name,
        )
        for item in request.tool_definitions
    ),
    model_config=EngineModelConfig(...),
    reasoning_effort=reasoning_effort,
    max_tokens=max_tokens,
)
```

DeepSeek Engine 再把系统提示、Skill 指令和 Skill 文件合成为 Harness 的系统提示：

```python
composed_system_prompt = _compose_system_prompt(
    system_prompt,
    skill_instructions,
    skill_files,
    inherited_prompt=inherited_system_prompt,
)
resolved_env["DSH_SYSTEM_PROMPT"] = composed_system_prompt
```

最后由 Harness SDK 的 Session 负责调用模型：

```python
result = sdk_session.run(request.prompt)
```

这里的 `request.prompt` 是用户本轮输入；系统提示、Skill、工具目录和模型配置已经在该 Harness 实例初始化时固定。平台不自己拼接供应商私有请求格式，也不在 API 线程直接调用模型。

## 14. 大模型如何调用 MCP

### 14.1 不是模型直接连 MCP

实际关系是：

```text
大模型
  ⇅ 由 Harness SDK 处理 tool call / tool result
Harness Agent Loop
  ⇅ MCP Client（Stdio）
Run-scoped MCP Proxy
  ⇅ MCP initialize / tools/list / tools/call
上游 MCP Server 子进程
  ⇅
DolphinScheduler 或其他外部服务
```

模型只看到 `EngineToolDefinition` 中的工具名称、描述和 JSON Schema；它不知道租户 SecretRef、上游命令、工作目录或数据库连接。

### 14.2 Run 启动时注册工具

当 `RuntimeRequest.mcp_servers` 非空时，`app.py:create_engine()` 先为每个固定 MCP Profile 解析启动参数，再交给 `DeepSeekHarnessEngine.for_run_request()`。链路是：

1. `McpStdioHost.resolve_launch_config()` 校验 Profile、命令绝对路径、cwd 根目录和 SecretRef。
2. `create_engine()` 构造 `McpProxyConfig`，写入 Profile 工具目录摘要、Run allowlist 和每个工具的 Schema 摘要。
3. `DeepSeekHarnessEngine.for_run_request()` 把这些 `McpProxyLaunch` 交给 DeepSeek Engine。
4. DeepSeek Engine 为每个 Profile 生成临时 JSON Proxy 配置和 Harness MCP Client Plugin patch。
5. Harness MCP Client 使用 `stdio` transport，执行 `python harness_engine/mcp_proxy.py --config <临时配置>`。
6. SecretRef 只通过短生命周期环境变量映射给 Proxy，不写入配置文件正文。
7. Proxy 启动后向上游 MCP Server 发起 `initialize` 和 `tools/list`，并校验完整目录摘要、工具名称、输入 Schema 摘要和当前 Run allowlist。

MCP 工具必须是 `READ` 或 `PREVIEW` 才能进入普通 Run：

```python
if definitions and any(
    item.risk_level not in {"READ", "PREVIEW"}
    for item in definitions
):
    raise DeepSeekConfigurationError("Run tools must be READ or PREVIEW")
```

`app.py:create_engine()` 的核心映射如下：

```python
proxy_launches = []
for runtime_server in runtime_request.mcp_servers:
    host = McpStdioHost(
        runtime_server.profile,
        directory_resolver=directory_resolver,
        secret_resolver=secret_resolver,
        allowed_commands=allowed_commands,
        allowed_working_directory_roots=allowed_cwd_roots,
    )
    launch = host.resolve_launch_config()
    proxy_launches.append(
        McpProxyLaunch(
            server_name=server_name,
            config=McpProxyConfig(
                command=str(launch.command),
                args=launch.args,
                cwd=str(launch.cwd),
                profile_tool_names=runtime_server.profile.enabled_tool_names,
                run_allowed_tool_names=runtime_server.run_allowed_tool_names,
                profile_catalog_sha256=runtime_server.profile.tool_catalog_sha256,
                expected_tool_schema_sha256=runtime_server.expected_tool_schema_sha256,
                environment_names=tuple(sorted(launch.environment)),
            ),
            environment=launch.environment,
        )
    )

engine = DeepSeekHarnessEngine.for_run_request(
    engine_request,
    mcp_proxy_launches=tuple(proxy_launches),
)
```

`WRITE` 工具不会被放进普通 Run 的工具目录；它必须先经过预览和提交人确认，再由独立 Approval Worker 执行。

### 14.3 模型发起一次工具调用

模型在 Agent Loop 中决定调用某个工具时，调用链如下：

```mermaid
sequenceDiagram
    participant M as 大模型
    participant H as Harness Agent Loop
    participant P as Run-scoped MCP Proxy
    participant S as 上游 MCP Server
    participant E as 外部服务

    M-->>H: tool_call(name, arguments)
    H->>P: MCP tools/call
    P->>P: 校验 allowlist 和 JSON 参数
    P->>S: session.call_tool(name, arguments)
    S->>E: 执行受控外部操作
    E-->>S: 外部结果
    S-->>P: CallToolResult
    P-->>H: tool_result / is_error
    H-->>M: 工具结果，继续下一轮推理
```

Proxy 的关键代码是：

```python
async def call_tool(_context, params):
    name = str(getattr(params, "name", ""))
    config.require_allowed(name)                 # 不在当前 Run allowlist 直接拒绝
    arguments = getattr(params, "arguments", None) or {}
    if not isinstance(arguments, Mapping):
        return CallToolResult(
            content=[TextContent(type="text", text="工具参数必须是 JSON 对象")],
            is_error=True,
        )
    return await asyncio.wait_for(
        session.call_tool(name, dict(arguments)),
        timeout=config.tool_timeout_ms / 1000,
    )
```

这里的 `session.call_tool()` 是 MCP SDK 的协议调用，不是平台自己定义的 HTTP API。上游 MCP Server 通过 stdin/stdout 与 Proxy 通信；模型不会获得外部服务地址、命令行参数或密钥。

### 14.4 工具事件如何回到平台

Harness 返回事件后，RuntimeAdapter 将其归一化为平台事件：

```text
assistant/tool_call → RuntimeEvent(span_type="TOOL", event_type="tool/call")
MCP 返回结果       → RuntimeEvent(span_type="TOOL", event_type="tool/result")
```

ControlPlane 再把事件转换为 TraceSpan，记录工具名称、状态、Schema/版本和稳定错误类别。完整 Secret、认证值和不必要的工具正文不会进入 MySQL、Trace 或日志。

### 14.5 失败边界

| 失败位置 | 平台行为 |
|---|---|
| MCP 命令不在 allowlist | Run 启动前失败，Run 为 `FAILED` |
| Profile 不是 ACTIVE | 不启动 MCP 子进程，Run 为 `FAILED` |
| `tools/list` 目录或 Schema 摘要漂移 | 拒绝运行，记录 `MCP_CATALOG_DRIFT` |
| 工具参数不是 JSON object | 返回 MCP 工具错误，不执行外部调用 |
| MCP 工具超时 | 清理 MCP 进程；如果已出站且结果不确定，Run 为 `UNKNOWN` |
| 模型请求 WRITE 工具 | 普通 Run 工具定义不包含 WRITE；调用路径无法通过 allowlist |
| Worker lease 丢失 | 取消 Harness/MCP，旧 Worker 不能继续写回 |

所以，模型调用 MCP 的核心不是“模型自己拿到 MCP 地址”，而是：平台固定工具定义和权限，Harness 负责 Agent Loop，MCP Proxy 负责协议转发和最后一道 allowlist 校验。
