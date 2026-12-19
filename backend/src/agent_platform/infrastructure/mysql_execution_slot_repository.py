"""MySQL 逐 Run 槽位仓储；通过用户偏好行锁串行化跨宿主并发配额检查。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from agent_platform.domain.common import generate_database_id
from agent_platform.domain.execution_slot import ExecutionSlotState, SandboxExecutionSlotLease
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import sha256_scope_key


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


class MySqlSandboxExecutionSlotRepository:
    """使用现有宿主行作为 claim 锁，避免并发 Worker 超领同一实例的槽位。"""

    _ACTIVE = ("PROVISIONING", "RUNNING", "STOPPING", "UNKNOWN")

    def __init__(self, connection_factory) -> None:
        self._connection_factory = connection_factory

    @contextmanager
    def _transaction(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            connection.start_transaction()
            yield connection, cursor
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
            connection.close()

    @staticmethod
    def _from_row(row) -> SandboxExecutionSlotLease:
        return SandboxExecutionSlotLease(
            slot_id=str(row[0]), platform_id=str(row[1]), tenant_id=str(row[2]),
            sandbox_instance_id=str(row[3]), run_id=str(row[4]), session_id=str(row[5]),
            worker_id=str(row[6]) if row[6] is not None else None,
            fencing_token=int(row[7]), state=ExecutionSlotState(str(row[8])),
            lease_expires_at=_utc(row[9]), provider_slot_ref=bytes(row[10]) if row[10] is not None else None,
            authorized_workspace_ids=tuple(
                json.loads(row[11]) if isinstance(row[11], (str, bytes, bytearray)) else (row[11] or ())
            ),
        )

    def claim(
        self, identity: IdentityContext, *, sandbox_instance_id: str, run_id: str,
        session_id: str, worker_id: str, max_slots: int, lease_expires_at: datetime,
        owner_user_id: str | None = None,
        authorized_workspace_ids: tuple[str, ...] = (),
    ) -> SandboxExecutionSlotLease | None:
        """原子创建 Run 槽位；宿主、租户、Session 和 Run 唯一约束共同限定范围。"""
        if not sandbox_instance_id or not run_id or not session_id or not worker_id or max_slots < 1:
            raise ValueError("slot claim identifiers and max_slots must be valid")
        if len(authorized_workspace_ids) != len(set(authorized_workspace_ids)) or any(
            len(value) != 26 or any(character not in "abcdefghijklmnopqrstuvwxyz234567" for character in value)
            for value in authorized_workspace_ids
        ):
            raise ValueError("authorized workspace identifiers are invalid")
        scope = (identity.platform_id, identity.tenant_id)
        slot_owner_user_id = owner_user_id or identity.user_id
        if not slot_owner_user_id.strip():
            raise ValueError("slot owner user id is required")
        owner_user_hash = sha256_scope_key(identity.tenant_id, slot_owner_user_id)
        columns = (
            "slot_id,platform_id,tenant_id,sandbox_instance_id,run_id,session_id,worker_id,"
            "fencing_token,state,lease_expires_at,provider_slot_ref,authorized_workspace_ids_json"
        )
        with self._transaction() as (_, cursor):
            # 所有该用户的 claim 先争用同一偏好行，跨多个宿主也只能一个接一个检查额度。
            cursor.execute(
                "INSERT INTO user_sandbox_concurrency_preferences "
                "(platform_id,tenant_id,user_id,max_concurrent_runs) VALUES (%s,%s,%s,1) "
                "ON DUPLICATE KEY UPDATE user_id=VALUES(user_id)",
                (*scope, slot_owner_user_id),
            )
            cursor.execute(
                "SELECT max_concurrent_runs FROM user_sandbox_concurrency_preferences "
                "WHERE platform_id=%s AND tenant_id=%s AND user_id=%s FOR UPDATE",
                (*scope, slot_owner_user_id),
            )
            preference_row = cursor.fetchone()
            if preference_row is None:
                raise RuntimeError("user concurrency arbitration row is unavailable")
            cursor.execute(
                "SELECT status FROM sandbox_instances WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND owner_user_hash=%s FOR UPDATE",
                (*scope, sandbox_instance_id, owner_user_hash),
            )
            instance_row = cursor.fetchone()
            if instance_row is None or str(instance_row[0]) != "RUNNING":
                return None
            cursor.execute(
                f"SELECT {columns} FROM sandbox_execution_slots WHERE platform_id=%s AND tenant_id=%s "
                "AND run_id=%s FOR UPDATE",
                (*scope, run_id),
            )
            existing = cursor.fetchone()
            if existing is not None:
                lease = self._from_row(existing)
                if lease.state is not ExecutionSlotState.STOPPED:
                    return lease if (
                        lease.worker_id == worker_id
                        and lease.state in {ExecutionSlotState.PROVISIONING, ExecutionSlotState.RUNNING}
                    ) else None
            cursor.execute(
                "SELECT COUNT(*) FROM sandbox_execution_slots slot "
                "JOIN sandbox_instances host ON host.platform_id=slot.platform_id "
                "AND host.tenant_id=slot.tenant_id AND host.sandbox_instance_id=slot.sandbox_instance_id "
                "WHERE slot.platform_id=%s AND slot.tenant_id=%s AND host.owner_user_hash=%s "
                "AND slot.state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (slot.state IN ('STOPPING','UNKNOWN') OR slot.lease_expires_at>CURRENT_TIMESTAMP(6))",
                (*scope, owner_user_hash),
            )
            if int(cursor.fetchone()[0]) >= min(max_slots, int(preference_row[0])):
                return None
            cursor.execute(
                "SELECT 1 FROM sandbox_execution_slots WHERE platform_id=%s AND tenant_id=%s "
                "AND session_id=%s AND state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (state IN ('STOPPING','UNKNOWN') OR lease_expires_at>CURRENT_TIMESTAMP(6)) LIMIT 1",
                (*scope, session_id),
            )
            if cursor.fetchone() is not None:
                return None
            slot_id = generate_database_id()
            token = (existing and self._from_row(existing).fencing_token + 1) or 1
            if existing is None:
                try:
                    cursor.execute(
                        "INSERT INTO sandbox_execution_slots "
                        "(platform_id,tenant_id,slot_id,sandbox_instance_id,run_id,session_id,worker_id,"
                        "fencing_token,state,lease_expires_at,authorized_workspace_ids_json) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'PROVISIONING',%s,%s)",
                        (*scope, slot_id, sandbox_instance_id, run_id, session_id, worker_id, token,
                         lease_expires_at, json.dumps(authorized_workspace_ids)),
                    )
                except Exception as error:
                    # 同一个 Run 若被不同宿主并发领取，租户内唯一键是最终仲裁；
                    # 冲突方回到队列而不把正常竞争误报为 Worker 故障。
                    if getattr(error, "errno", None) == 1062:
                        return None
                    raise
            else:
                slot_id = str(existing[0])
                cursor.execute(
                    "UPDATE sandbox_execution_slots SET sandbox_instance_id=%s,session_id=%s,worker_id=%s,"
                    "fencing_token=%s,state='PROVISIONING',lease_expires_at=%s,provider_slot_ref=NULL,"
                    "authorized_workspace_ids_json=%s "
                    "WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s",
                    (sandbox_instance_id, session_id, worker_id, token, lease_expires_at,
                     json.dumps(authorized_workspace_ids), *scope, slot_id),
                )
            cursor.execute(
                "UPDATE sandbox_instances SET idle_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND status='RUNNING' AND current_run_id IS NULL",
                (*scope, sandbox_instance_id),
            )
            if cursor.rowcount not in {0, 1}:
                raise RuntimeError("shared sandbox host state changed during slot claim")
            return SandboxExecutionSlotLease(
                slot_id, identity.platform_id, identity.tenant_id, sandbox_instance_id, run_id,
                session_id, worker_id, token, ExecutionSlotState.PROVISIONING, lease_expires_at,
                authorized_workspace_ids=authorized_workspace_ids,
            )

    def renew(self, identity, slot, *, worker_id, fencing_token, lease_expires_at) -> bool:
        """仅活动且令牌匹配的 Worker 可以延长当前 Run 租约。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE sandbox_execution_slots SET lease_expires_at=%s WHERE platform_id=%s AND tenant_id=%s "
                "AND slot_id=%s AND run_id=%s AND worker_id=%s AND fencing_token=%s "
                "AND state IN ('PROVISIONING','RUNNING') AND lease_expires_at>CURRENT_TIMESTAMP(6)",
                (lease_expires_at, identity.platform_id, identity.tenant_id, slot.slot_id,
                 slot.run_id, worker_id, fencing_token),
            )
            return cursor.rowcount == 1

    def bind_provider_slot(self, identity, slot, *, worker_id, fencing_token, provider_slot_ref) -> bool:
        """在完成启动后绑定不透明 Provider 引用并进入 RUNNING。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE sandbox_execution_slots SET provider_slot_ref=%s,state='RUNNING' "
                "WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s AND run_id=%s AND worker_id=%s "
                "AND fencing_token=%s AND state='PROVISIONING' AND lease_expires_at>CURRENT_TIMESTAMP(6)",
                (provider_slot_ref, identity.platform_id, identity.tenant_id, slot.slot_id,
                 slot.run_id, worker_id, fencing_token),
            )
            return cursor.rowcount == 1

    def release(self, identity, slot, *, worker_id, fencing_token) -> bool:
        """仅持有有效令牌的 Worker 可确认释放；未知状态保留额度等待回收器处理。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE sandbox_execution_slots SET state='STOPPED',worker_id=NULL,lease_expires_at=NULL,"
                "provider_slot_ref=NULL WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s AND run_id=%s "
                "AND worker_id=%s AND fencing_token=%s "
                "AND state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN')",
                (identity.platform_id, identity.tenant_id, slot.slot_id, slot.run_id, worker_id, fencing_token),
            )
            return cursor.rowcount == 1

    def release_shared_slot(
        self, identity, slot, *, worker_id, fencing_token, idle_expires_at
    ) -> tuple[str, str | None]:
        """回收 Run 后在同一事务检查剩余槽位，避免空闲宿主过早停止。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT status,provider_ref,current_run_id FROM sandbox_instances WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s FOR UPDATE",
                (identity.platform_id, identity.tenant_id, slot.sandbox_instance_id),
            )
            host = cursor.fetchone()
            if host is None or str(host[0]) not in {"RUNNING", "STOPPED"}:
                raise RuntimeError("shared sandbox host cannot release this execution slot")
            cursor.execute(
                "UPDATE sandbox_execution_slots SET state='STOPPED',worker_id=NULL,lease_expires_at=NULL,"
                "provider_slot_ref=NULL WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s AND run_id=%s "
                "AND worker_id=%s AND fencing_token=%s AND state IN ('PROVISIONING','RUNNING','STOPPING')",
                (identity.platform_id, identity.tenant_id, slot.slot_id, slot.run_id, worker_id, fencing_token),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("execution slot fencing lease is stale")
            if str(host[0]) == "STOPPED":
                return "STOPPED", None
            host_run_id = str(host[2]) if host[2] is not None else None
            if host_run_id is not None and host_run_id == slot.run_id:
                cursor.execute(
                    "SELECT state FROM runs WHERE platform_id=%s AND tenant_id=%s AND run_id=%s FOR UPDATE",
                    (identity.platform_id, identity.tenant_id, slot.run_id),
                )
                run_row = cursor.fetchone()
                if run_row is None or str(run_row[0]) not in {"SUCCEEDED", "FAILED", "CANCELLED", "UNKNOWN"}:
                    raise RuntimeError("legacy host lease is still owned by a non-terminal Run")
                cursor.execute(
                    "UPDATE sandbox_instances SET current_run_id=NULL,current_worker_id=NULL,"
                    "lease_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s "
                    "AND status='RUNNING' AND current_run_id=%s",
                    (identity.platform_id, identity.tenant_id, slot.sandbox_instance_id, slot.run_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("legacy host Run lease changed while releasing its execution slot")
                host_run_id = None
            cursor.execute(
                "SELECT COUNT(*) FROM sandbox_execution_slots WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (state IN ('STOPPING','UNKNOWN') OR lease_expires_at>CURRENT_TIMESTAMP(6))",
                (identity.platform_id, identity.tenant_id, slot.sandbox_instance_id),
            )
            if int(cursor.fetchone()[0]) > 0:
                return "RUNNING", str(host[1]) if host[1] is not None else None
            keep_idle = idle_expires_at is not None and idle_expires_at > datetime.now(UTC)
            state = "IDLE" if keep_idle else "STOPPING"
            cursor.execute(
                "UPDATE sandbox_instances SET status=%s,current_run_id=NULL,current_worker_id=NULL,"
                "lease_expires_at=NULL,idle_expires_at=%s WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND status='RUNNING' AND current_run_id IS NULL "
                "AND current_worker_id IS NULL",
                (state, idle_expires_at if keep_idle else None,
                 identity.platform_id, identity.tenant_id, slot.sandbox_instance_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("shared sandbox host state changed during slot release")
            return state, str(host[1]) if host[1] is not None else None

    def mark_unknown(self, identity, slot, *, worker_id, fencing_token) -> bool:
        """清理/启动结果不确定时保留 slot 额度，拒绝其余 Run 抢占未知进程。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE sandbox_execution_slots SET state='UNKNOWN',lease_expires_at=NULL "
                "WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s AND run_id=%s AND worker_id=%s "
                "AND fencing_token=%s AND state IN ('PROVISIONING','RUNNING','STOPPING')",
                (identity.platform_id, identity.tenant_id, slot.slot_id, slot.run_id, worker_id, fencing_token),
            )
            return cursor.rowcount == 1

    def idle_host_if_empty(self, identity, sandbox_instance_id, *, idle_expires_at):
        """回收 slot 启动前失败的空宿主；父行锁与 claim 共用同一串行化边界。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT status,provider_ref,current_run_id,current_worker_id FROM sandbox_instances "
                "WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s FOR UPDATE",
                (identity.platform_id, identity.tenant_id, sandbox_instance_id),
            )
            host = cursor.fetchone()
            if host is None or str(host[0]) != "RUNNING":
                raise RuntimeError("shared sandbox host is not RUNNING")
            # 旧式 Run lease 仍拥有宿主时，不能把它误判为空共享宿主并写成 IDLE/STOPPING。
            if host[2] is not None or host[3] is not None:
                return "RUNNING", str(host[1]) if host[1] is not None else None
            cursor.execute(
                "SELECT COUNT(*) FROM sandbox_execution_slots WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (state IN ('STOPPING','UNKNOWN') OR lease_expires_at>CURRENT_TIMESTAMP(6))",
                (identity.platform_id, identity.tenant_id, sandbox_instance_id),
            )
            if int(cursor.fetchone()[0]) > 0:
                return "RUNNING", str(host[1]) if host[1] is not None else None
            keep_idle = idle_expires_at is not None and idle_expires_at > datetime.now(UTC)
            state = "IDLE" if keep_idle else "STOPPING"
            cursor.execute(
                "UPDATE sandbox_instances SET status=%s,current_run_id=NULL,current_worker_id=NULL,"
                "lease_expires_at=NULL,idle_expires_at=%s WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND status='RUNNING' AND current_run_id IS NULL "
                "AND current_worker_id IS NULL",
                (state, idle_expires_at if keep_idle else None,
                 identity.platform_id, identity.tenant_id, sandbox_instance_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("shared sandbox host state changed before idle transition")
            return state, str(host[1]) if host[1] is not None else None

    def personal_active_count(self, identity, *, owner_user_hash):
        """租户内按 sandbox owner hash 聚合活动槽位数，不回传槽位或实例标识。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT COUNT(*) FROM sandbox_execution_slots slot "
                "JOIN sandbox_instances host ON host.platform_id=slot.platform_id "
                "AND host.tenant_id=slot.tenant_id AND host.sandbox_instance_id=slot.sandbox_instance_id "
                "WHERE slot.platform_id=%s AND slot.tenant_id=%s AND host.owner_user_hash=%s "
                "AND slot.state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (slot.state IN ('STOPPING','UNKNOWN') OR slot.lease_expires_at>CURRENT_TIMESTAMP(6))",
                (identity.platform_id, identity.tenant_id, owner_user_hash),
            )
            return int(cursor.fetchone()[0])

    def has_active_run(self, identity, run_id):
        """只接受该平台和租户下仍有效或等待回收的 Run slot。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT 1 FROM sandbox_execution_slots WHERE platform_id=%s AND tenant_id=%s AND run_id=%s "
                "AND state='RUNNING' AND lease_expires_at>CURRENT_TIMESTAMP(6) LIMIT 1",
                (identity.platform_id, identity.tenant_id, run_id),
            )
            return cursor.fetchone() is not None

    def shared_workspace_lease_allows(
        self, identity, *, workspace_id, owner_run_id, owner_worker_id,
        sibling_run_id, sibling_worker_id,
    ):
        """验证共享 Workspace 的两次访问来自同一 per-user 宿主的活动 slot。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT 1 FROM sandbox_execution_slots owner_slot "
                "JOIN sandbox_execution_slots sibling_slot ON sibling_slot.platform_id=owner_slot.platform_id "
                "AND sibling_slot.tenant_id=owner_slot.tenant_id "
                "AND sibling_slot.sandbox_instance_id=owner_slot.sandbox_instance_id "
                "JOIN runs owner_run ON owner_run.platform_id=owner_slot.platform_id "
                "AND owner_run.tenant_id=owner_slot.tenant_id AND owner_run.run_id=owner_slot.run_id "
                "JOIN runs sibling_run ON sibling_run.platform_id=sibling_slot.platform_id "
                "AND sibling_run.tenant_id=sibling_slot.tenant_id AND sibling_run.run_id=sibling_slot.run_id "
                "WHERE owner_slot.platform_id=%s AND owner_slot.tenant_id=%s "
                "AND owner_slot.run_id=%s AND owner_slot.worker_id=%s "
                "AND sibling_slot.run_id=%s AND sibling_slot.worker_id=%s "
                "AND owner_slot.state='RUNNING' AND owner_slot.lease_expires_at>CURRENT_TIMESTAMP(6) "
                "AND sibling_slot.state='RUNNING' AND sibling_slot.lease_expires_at>CURRENT_TIMESTAMP(6) "
                "AND JSON_CONTAINS(owner_slot.authorized_workspace_ids_json,JSON_QUOTE(%s)) "
                "AND JSON_CONTAINS(sibling_slot.authorized_workspace_ids_json,JSON_QUOTE(%s)) "
                "AND owner_run.submitted_by_user_id=sibling_run.submitted_by_user_id "
                "AND JSON_UNQUOTE(JSON_EXTRACT(owner_run.snapshot_json,'$.sandbox_scope_key_hash'))="
                "JSON_UNQUOTE(JSON_EXTRACT(sibling_run.snapshot_json,'$.sandbox_scope_key_hash')) "
                "AND JSON_UNQUOTE(JSON_EXTRACT(owner_run.snapshot_json,'$.sandbox_policy_fingerprint'))="
                "JSON_UNQUOTE(JSON_EXTRACT(sibling_run.snapshot_json,'$.sandbox_policy_fingerprint')) "
                "AND JSON_UNQUOTE(JSON_EXTRACT(owner_run.snapshot_json,'$.execution_isolation_policy.reuse_scope'))='PER_USER'",
                (identity.platform_id, identity.tenant_id, owner_run_id, owner_worker_id,
                 sibling_run_id, sibling_worker_id, workspace_id, workspace_id),
            )
            return cursor.fetchone() is not None

    def active_workspace_ids(self, identity, sandbox_instance_id):
        """返回仍在运行或等待回收的 slot Workspace ID 联集。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT authorized_workspace_ids_json FROM sandbox_execution_slots "
                "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s "
                "AND state IN ('PROVISIONING','RUNNING','STOPPING','UNKNOWN') "
                "AND (state IN ('STOPPING','UNKNOWN') OR lease_expires_at>CURRENT_TIMESTAMP(6))",
                (identity.platform_id, identity.tenant_id, sandbox_instance_id),
            )
            values = set()
            for row in cursor.fetchall():
                raw = row[0]
                ids = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else (raw or ())
                values.update(str(value) for value in ids)
            return frozenset(values)

    def fence_expired(
        self, *, now: datetime, worker_id: str = "slot-reclaimer", limit: int = 100,
        platform_id: str | None = None,
    ) -> tuple[SandboxExecutionSlotLease, ...]:
        """批量围栏过期槽位；返回值供回收 Worker 检查/停止对应单 Run 进程树。"""
        if not worker_id.strip() or limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        fenced: list[SandboxExecutionSlotLease] = []
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT slot_id,platform_id,tenant_id,sandbox_instance_id,run_id,session_id,worker_id,"
                "fencing_token,state,lease_expires_at,provider_slot_ref,authorized_workspace_ids_json "
                "FROM sandbox_execution_slots "
                "WHERE (state='UNKNOWN' OR "
                "(state IN ('PROVISIONING','RUNNING') AND lease_expires_at<=%s)) "
                + ("AND platform_id=%s " if platform_id is not None else "")
                + "ORDER BY CASE WHEN state='UNKNOWN' THEN 0 ELSE 1 END,lease_expires_at,slot_id "
                "LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, *((platform_id,) if platform_id is not None else ()), limit),
            )
            for row in cursor.fetchall():
                lease = self._from_row(row)
                cursor.execute(
                    "UPDATE sandbox_execution_slots SET state='STOPPING',worker_id=%s,fencing_token=fencing_token+1 "
                    "WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s AND fencing_token=%s "
                    "AND state IN ('PROVISIONING','RUNNING','UNKNOWN')",
                    (worker_id, lease.platform_id, lease.tenant_id, lease.slot_id, lease.fencing_token),
                )
                if cursor.rowcount == 1:
                    fenced.append(SandboxExecutionSlotLease(
                        lease.slot_id, lease.platform_id, lease.tenant_id, lease.sandbox_instance_id,
                        lease.run_id, lease.session_id, worker_id, lease.fencing_token + 1,
                        ExecutionSlotState.STOPPING, lease.lease_expires_at, lease.provider_slot_ref,
                        lease.authorized_workspace_ids,
                    ))
        return tuple(fenced)
