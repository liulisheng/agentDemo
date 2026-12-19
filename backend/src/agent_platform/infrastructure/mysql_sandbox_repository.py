"""MySQL 沙箱租约仓储，使用租户行锁原子维护并发额度和 scope 排队。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.execution_isolation import SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance, SandboxInstanceStatus, sha256_scope_key

_KEEP_PROVIDER_REF = object()


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


class MySqlSandboxInstanceRepository:
    """沙箱实例范围始终包含 platform_id/tenant_id，租约操作必须 fencing。"""

    _COLUMNS = (
        "sandbox_instance_id,platform_id,tenant_id,owner_user_hash,scope_type,scope_key_hash,"
        "policy_fingerprint,policy_version,provider_kind,runtime_class,provider_ref,status,current_run_id,"
        "current_worker_id,fencing_token,lease_expires_at,idle_expires_at"
    )
    _ACTIVE_STATES = ("PROVISIONING", "RUNNING", "IDLE", "STOPPING", "UNKNOWN")

    def __init__(self, connection_factory) -> None:
        self._connection_factory = connection_factory

    def get_concurrency_preference(self, identity: IdentityContext) -> int:
        """只按认证上下文读取个人偏好，缺省值为串行上限 1。"""
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT max_concurrent_runs FROM user_sandbox_concurrency_preferences "
                "WHERE platform_id=%s AND tenant_id=%s AND user_id=%s",
                (identity.platform_id, identity.tenant_id, identity.user_id),
            )
            row = cursor.fetchone()
        return int(row[0]) if row else 1

    def set_concurrency_preference(self, identity: IdentityContext, value: int) -> int:
        """事务式 upsert，用户标识始终取自认证上下文而非请求体。"""
        if not 1 <= value <= 10:
            raise DomainError("INVALID_ARGUMENT", "个人并发上限必须在 1 至 10 之间")
        with self._transaction() as (_, cursor):
            cursor.execute(
                "INSERT INTO user_sandbox_concurrency_preferences "
                "(platform_id,tenant_id,user_id,max_concurrent_runs) VALUES (%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE max_concurrent_runs=VALUES(max_concurrent_runs)",
                (identity.platform_id, identity.tenant_id, identity.user_id, value),
            )
        return value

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

    @contextmanager
    def _reader(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            yield connection, cursor
        finally:
            cursor.close()
            connection.close()

    def get_instance(self, identity: IdentityContext, sandbox_instance_id: str) -> SandboxInstance | None:
        """在认证平台/租户范围内读取一个宿主的 opaque Provider 元数据。"""
        with self._reader() as (_, cursor):
            cursor.execute(
                f"SELECT {self._COLUMNS} FROM sandbox_instances WHERE platform_id=%s "
                "AND tenant_id=%s AND sandbox_instance_id=%s",
                (*self._scope(identity), sandbox_instance_id),
            )
            row = cursor.fetchone()
        return self._from_row(row) if row is not None else None

    @staticmethod
    def _scope(identity: IdentityContext) -> tuple[str, str]:
        return identity.platform_id, identity.tenant_id

    def personal_usage(
        self, identity: IdentityContext, *, run_ids: tuple[str, ...], now: datetime
    ) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
        """只读查询本人空闲实例和额度阻塞；审计缺失时不推断最近对话。"""
        owner = sha256_scope_key(identity.tenant_id, identity.user_id)
        scope = (*self._scope(identity), owner)
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT COUNT(*) FROM sandbox_instances WHERE platform_id=%s AND tenant_id=%s "
                "AND owner_user_hash=%s AND status IN ('PROVISIONING','RUNNING','IDLE','STOPPING','UNKNOWN')",
                scope,
            )
            count = int(cursor.fetchone()[0])
            cursor.execute(
                "SELECT s.sandbox_instance_id,s.scope_type,s.idle_expires_at,"
                "JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.conversation_id')),"
                "JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.employee_id')) "
                "FROM sandbox_instances s LEFT JOIN audit_events a ON a.platform_id=s.platform_id "
                "AND a.tenant_id=s.tenant_id AND a.event_id=(SELECT x.event_id FROM audit_events x "
                "WHERE x.platform_id=s.platform_id AND x.tenant_id=s.tenant_id "
                "AND x.resource_id=s.sandbox_instance_id AND x.event_type='SANDBOX_RUN_RELEASED' "
                "ORDER BY x.created_at DESC,x.event_id DESC LIMIT 1) "
                "LEFT JOIN runs r ON r.platform_id=s.platform_id AND r.tenant_id=s.tenant_id "
                "AND r.run_id=a.run_id AND r.submitted_by_user_id=%s "
                "WHERE s.platform_id=%s AND s.tenant_id=%s AND s.owner_user_hash=%s AND s.status='IDLE' "
                "ORDER BY s.idle_expires_at,s.sandbox_instance_id",
                (identity.user_id, *scope),
            )
            idle = [
                {"id": row[0], "scope_type": row[1], "expires_at": _utc(row[2]),
                 "conversation_id": row[3] if row[3] != "null" else None, "employee_id": row[4]}
                for row in cursor.fetchall()
            ]
            if not run_ids or not idle:
                return count, idle, []
            placeholders = ",".join("%s" for _ in run_ids)
            cursor.execute(
                "SELECT r.run_id,JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,"
                "'$.execution_isolation_policy.max_active_sandboxes_per_user')), "
                "EXISTS(SELECT 1 FROM sandbox_instances s WHERE s.platform_id=r.platform_id "
                "AND s.tenant_id=r.tenant_id "
                "AND s.scope_key_hash=JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.sandbox_scope_key_hash')) "
                "AND s.policy_fingerprint=JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.sandbox_policy_fingerprint')) "
                "AND s.status='IDLE' AND s.idle_expires_at>%s) "
                "FROM runs r WHERE r.platform_id=%s AND r.tenant_id=%s AND r.submitted_by_user_id=%s "
                "AND r.state='QUEUED' AND r.orchestration_id IS NULL AND r.task_id IS NULL "
                "AND r.parent_run_id IS NULL "
                "AND JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.execution_isolation_policy.mode'))='SANDBOX_REQUIRED' "
                "AND JSON_EXTRACT(r.snapshot_json,'$.sandbox_scope_key_hash') IS NOT NULL "
                "AND JSON_UNQUOTE(JSON_EXTRACT(r.snapshot_json,'$.sandbox_owner_user_hash'))=%s "
                f"AND r.run_id IN ({placeholders})",
                (now.replace(tzinfo=None), identity.platform_id, identity.tenant_id, identity.user_id, owner, *run_ids),
            )
            blocked = []
            for run_id, limit, reusable in cursor.fetchall():
                if limit is not None and str(limit).isdigit() and 0 < int(limit) <= count and not reusable:
                    blocked.append({"run_id": run_id, "used": count, "limit": int(limit)})
        return count, idle, blocked

    def claim_idle_for_stop(
        self, identity: IdentityContext, sandbox_instance_id: str, owner_user_hash: str
    ) -> SandboxInstance:
        """仅在锁内仍为本人的 IDLE 时进入 STOPPING，防止与复用竞争。"""
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            if current.owner_user_hash != owner_user_hash:
                raise DomainError("RESOURCE_NOT_FOUND", "空闲沙箱不存在")
            if current.status is not SandboxInstanceStatus.IDLE:
                raise DomainError("INVALID_STATE", "沙箱已被复用或正在回收")
            cursor.execute(
                "UPDATE sandbox_instances SET status='STOPPING',fencing_token=fencing_token+1,"
                "current_worker_id='owner-stop',lease_expires_at=TIMESTAMPADD(SECOND,120,CURRENT_TIMESTAMP(6)),"
                "idle_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND owner_user_hash=%s AND status='IDLE'",
                (*self._scope(identity), sandbox_instance_id, owner_user_hash),
            )
            if cursor.rowcount != 1:
                raise DomainError("INVALID_STATE", "沙箱已被复用或正在回收")
            return self._replace_lease(
                current, None, "owner-stop", current.fencing_token + 1,
                datetime.now(UTC) + timedelta(seconds=120),
                status=SandboxInstanceStatus.STOPPING,
                idle_expires_at=None,
            )

    def reserve(
        self,
        identity: IdentityContext,
        *,
        owner_user_hash: str,
        scope_type: SandboxReuseScope,
        scope_key_hash: str,
        policy_fingerprint: str,
        policy_version: int,
        provider_kind: str,
        runtime_class: str,
        run_id: str,
        worker_id: str,
        lease_expires_at: datetime,
        idle_ttl_seconds: int,
        max_active_sandboxes_per_user: int,
        max_active_sandboxes_per_tenant: int,
        now: datetime,
        share_running: bool = False,
    ) -> SandboxInstance | None:
        scope = (*self._scope(identity), scope_type.value, scope_key_hash, policy_fingerprint)
        with self._transaction() as (_, cursor):
            # 锁租户父行把不同 scope 的额度检查串行化，避免并发事务都读到未超额。
            cursor.execute(
                "SELECT tenant_id FROM tenants WHERE platform_id=%s AND tenant_id=%s FOR UPDATE",
                self._scope(identity),
            )
            if cursor.fetchone() is None:
                raise DomainError("RESOURCE_NOT_FOUND", "租户不存在")
            cursor.execute(
                f"SELECT {self._COLUMNS} FROM sandbox_instances WHERE platform_id=%s "
                "AND tenant_id=%s AND scope_type=%s AND scope_key_hash=%s "
                "AND policy_fingerprint=%s FOR UPDATE",
                scope,
            )
            row = cursor.fetchone()
            if row is not None:
                instance = self._from_row(row)
                if (
                    share_running
                    and scope_type is SandboxReuseScope.PER_USER
                    and instance.status is SandboxInstanceStatus.RUNNING
                    and instance.provider_ref is not None
                    and instance.current_run_id is None
                    and instance.current_worker_id is None
                ):
                    return instance
                if instance.status is SandboxInstanceStatus.IDLE:
                    if instance.idle_expires_at is None or instance.idle_expires_at <= now:
                        return None
                    if instance.provider_ref is None:
                        raise DomainError("SANDBOX_STATE_INVALID", "空闲沙箱缺少 Provider 引用")
                    token = instance.fencing_token + 1
                    cursor.execute(
                        "UPDATE sandbox_instances SET status='RUNNING',current_run_id=%s,"
                        "current_worker_id=%s,fencing_token=%s,lease_expires_at=%s,idle_expires_at=NULL "
                        "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s "
                        "AND status='IDLE' AND fencing_token=%s",
                        (
                            run_id, worker_id, token, lease_expires_at,
                            *self._scope(identity), instance.sandbox_instance_id, instance.fencing_token,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise DomainError("SANDBOX_LEASE_CONFLICT", "沙箱空闲租约已被其他 Worker 获取")
                    return self._replace_lease(
                        instance,
                        run_id,
                        worker_id,
                        token,
                        lease_expires_at,
                        status=SandboxInstanceStatus.RUNNING,
                        idle_expires_at=None,
                    )
                if instance.status in {
                    SandboxInstanceStatus.STOPPED,
                    SandboxInstanceStatus.FAILED,
                }:
                    token = instance.fencing_token + 1
                    cursor.execute(
                        "UPDATE sandbox_instances SET status='PROVISIONING',provider_ref=NULL,"
                        "current_run_id=%s,current_worker_id=%s,fencing_token=%s,lease_expires_at=%s,"
                        "idle_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                        "AND sandbox_instance_id=%s AND status=%s AND fencing_token=%s",
                        (
                            run_id, worker_id, token, lease_expires_at,
                            *self._scope(identity), instance.sandbox_instance_id,
                            instance.status.value, instance.fencing_token,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise DomainError("SANDBOX_LEASE_CONFLICT", "沙箱实例状态已变化")
                    return self._replace_lease(
                        instance, run_id, worker_id, token, lease_expires_at,
                        status=SandboxInstanceStatus.PROVISIONING, provider_ref=None,
                    )
                return None

            placeholders = ",".join(["%s"] * len(self._ACTIVE_STATES))
            cursor.execute(
                "SELECT COUNT(*),SUM(owner_user_hash=%s) FROM sandbox_instances "
                "WHERE platform_id=%s AND tenant_id=%s AND status IN ("
                + placeholders
                + ")",
                (owner_user_hash, *self._scope(identity), *self._ACTIVE_STATES),
            )
            counts = cursor.fetchone()
            tenant_count = int(counts[0] or 0)
            user_count = int(counts[1] or 0)
            if (
                tenant_count >= max_active_sandboxes_per_tenant
                or user_count >= max_active_sandboxes_per_user
            ):
                return None
            sandbox_instance_id = generate_database_id()
            cursor.execute(
                "INSERT INTO sandbox_instances "
                "(platform_id,tenant_id,sandbox_instance_id,owner_user_hash,scope_type,scope_key_hash,"
                "policy_fingerprint,policy_version,provider_kind,runtime_class,provider_ref,status,current_run_id,"
                "current_worker_id,fencing_token,lease_expires_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NULL,'PROVISIONING',%s,%s,1,%s)",
                (
                    *self._scope(identity), sandbox_instance_id, owner_user_hash, scope_type.value,
                    scope_key_hash, policy_fingerprint, policy_version, provider_kind, runtime_class,
                    run_id, worker_id, lease_expires_at,
                ),
            )
            return SandboxInstance(
                sandbox_instance_id=sandbox_instance_id,
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                owner_user_hash=owner_user_hash,
                scope_type=scope_type,
                scope_key_hash=scope_key_hash,
                policy_fingerprint=policy_fingerprint,
                policy_version=policy_version,
                provider_kind=provider_kind,
                runtime_class=runtime_class,
                provider_ref=None,
                status=SandboxInstanceStatus.PROVISIONING,
                current_run_id=run_id,
                current_worker_id=worker_id,
                fencing_token=1,
                lease_expires_at=lease_expires_at,
            )

    def mark_running(
        self,
        identity: IdentityContext,
        sandbox_instance_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        provider_ref: str,
        now: datetime,
    ) -> SandboxInstance:
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.PROVISIONING:
                raise DomainError("SANDBOX_STATE_INVALID", "只有 PROVISIONING 实例可以启动")
            cursor.execute(
                "UPDATE sandbox_instances SET status='RUNNING',provider_ref=%s "
                "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s "
                "AND status='PROVISIONING' AND current_run_id=%s AND current_worker_id=%s "
                "AND fencing_token=%s AND lease_expires_at>%s",
                (
                    provider_ref, *self._scope(identity), sandbox_instance_id,
                    run_id, worker_id, fencing_token, now,
                ),
            )
            if cursor.rowcount != 1:
                raise DomainError("SANDBOX_STALE_FENCE", "沙箱启动租约已失效")
            return self._replace_lease(
                current, run_id, worker_id, fencing_token, current.lease_expires_at,
                status=SandboxInstanceStatus.RUNNING, provider_ref=provider_ref,
            )

    def attach_provider_ref(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, provider_ref: str, now: datetime,
    ) -> SandboxInstance:
        """启动前保存容器句柄，避免回收器无法识别已创建但未启动的容器。"""
        if not provider_ref.strip():
            raise ValueError("provider_ref must not be blank")
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.PROVISIONING:
                raise DomainError("SANDBOX_STATE_INVALID", "只有 PROVISIONING 宿主可绑定 Provider 引用")
            cursor.execute(
                "UPDATE sandbox_instances SET provider_ref=%s WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND status='PROVISIONING' AND current_run_id=%s "
                "AND current_worker_id=%s AND fencing_token=%s AND lease_expires_at>%s",
                (provider_ref, *self._scope(identity), sandbox_instance_id, run_id, worker_id, fencing_token, now),
            )
            if cursor.rowcount not in {0, 1}:
                raise DomainError("SANDBOX_STALE_FENCE", "容器引用绑定租约已失效")
            return self._replace_lease(
                current, run_id, worker_id, fencing_token, current.lease_expires_at,
                status=SandboxInstanceStatus.PROVISIONING, provider_ref=provider_ref,
            )

    def activate_shared_host(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, now: datetime, idle_grace_seconds: int = 30,
    ) -> SandboxInstance:
        """转为由逐 Run slot 管理的 RUNNING 宿主，避免单 Run 租约过期误停共享实例。"""
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.RUNNING or current.provider_ref is None:
                raise DomainError("SANDBOX_STATE_INVALID", "只有健康 RUNNING 实例可以共享")
            cursor.execute(
                "UPDATE sandbox_instances SET current_run_id=NULL,current_worker_id=NULL,lease_expires_at=NULL,"
                "idle_expires_at=%s "
                "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s AND status='RUNNING' "
                "AND current_run_id=%s AND current_worker_id=%s AND fencing_token=%s AND lease_expires_at>%s",
                (now + timedelta(seconds=max(1, idle_grace_seconds)), *self._scope(identity),
                 sandbox_instance_id, run_id, worker_id, fencing_token, now),
            )
            if cursor.rowcount != 1:
                raise DomainError("SANDBOX_STALE_FENCE", "共享宿主激活租约已失效")
            return self._replace_lease(
                current, None, None, fencing_token, None,
                status=SandboxInstanceStatus.RUNNING, provider_ref=current.provider_ref,
                idle_expires_at=now + timedelta(seconds=max(1, idle_grace_seconds)),
            )

    def mark_shared_host_active(self, identity, sandbox_instance_id) -> None:
        """slot claim 成功后清除启动保护 TTL，当前宿主由 slot lease 续期。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE sandbox_instances SET idle_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND status='RUNNING' AND current_run_id IS NULL",
                (*self._scope(identity), sandbox_instance_id),
            )
            if cursor.rowcount != 1:
                raise DomainError("SANDBOX_STATE_INVALID", "共享宿主不处于 RUNNING 状态")

    def reconcile_shared_host(self, identity, sandbox_instance_id, *, idle_expires_at):
        """无剩余 slot 时由 slot 仓储事务调用并转为空闲或待回收。"""
        raise RuntimeError("MySQL shared host reconciliation must be performed in the slot transaction")

    def release(
        self,
        identity: IdentityContext,
        sandbox_instance_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        idle_expires_at: datetime | None,
        now: datetime,
    ) -> SandboxInstance:
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.RUNNING:
                raise DomainError("SANDBOX_STATE_INVALID", "只有 RUNNING 实例可以释放")
            keep_idle = idle_expires_at is not None and idle_expires_at > now
            status = "IDLE" if keep_idle else "STOPPING"
            cursor.execute(
                "UPDATE sandbox_instances SET status=%s,current_run_id=NULL,current_worker_id=NULL,"
                "lease_expires_at=NULL,idle_expires_at=%s WHERE platform_id=%s AND tenant_id=%s "
                "AND sandbox_instance_id=%s AND current_run_id=%s AND current_worker_id=%s "
                "AND fencing_token=%s AND lease_expires_at>%s",
                (
                    status, idle_expires_at if keep_idle else None, *self._scope(identity),
                    sandbox_instance_id, run_id, worker_id, fencing_token, now,
                ),
            )
            if cursor.rowcount != 1:
                raise DomainError("SANDBOX_STALE_FENCE", "沙箱释放租约已失效")
            return self._replace_lease(
                current,
                None,
                None,
                fencing_token,
                None,
                status=SandboxInstanceStatus.IDLE if keep_idle else SandboxInstanceStatus.STOPPING,
                idle_expires_at=idle_expires_at if keep_idle else None,
            )

    def list_expired_idle(self, now: datetime, *, limit: int = 100) -> tuple[SandboxInstance, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._reader() as (_, cursor):
            cursor.execute(
                f"SELECT {self._COLUMNS} FROM sandbox_instances WHERE "
                "((status='IDLE' AND idle_expires_at<=%s) OR "
                "(status='STOPPING' AND (current_worker_id IS NULL OR lease_expires_at<=%s)) "
                "OR status='UNKNOWN') "
                "ORDER BY COALESCE(idle_expires_at,updated_at),sandbox_instance_id LIMIT %s",
                (now, now, limit),
            )
            rows = cursor.fetchall()
        return tuple(self._from_row(row) for row in rows)

    def reclaim_expired_leases(
        self, now: datetime, *, limit: int = 100
    ) -> tuple[SandboxInstance, ...]:
        """先 fencing 失联 Worker，再把实例交给清理器，绝不自动复用。"""
        if limit < 1:
            raise ValueError("limit must be positive")
        reclaimed: list[SandboxInstance] = []
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT platform_id,tenant_id,sandbox_instance_id FROM sandbox_instances "
                "WHERE (status IN ('PROVISIONING','RUNNING') AND lease_expires_at<=%s) "
                "OR (status='RUNNING' AND current_run_id IS NULL AND lease_expires_at IS NULL "
                "AND idle_expires_at<=%s) "
                "ORDER BY COALESCE(lease_expires_at,idle_expires_at),sandbox_instance_id LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, now, limit),
            )
            rows = cursor.fetchall()
            for platform_id, tenant_id, sandbox_instance_id in rows:
                identity = IdentityContext(
                    str(platform_id), str(tenant_id), "sandbox-reclaimer",
                    frozenset(), auth_source="worker",
                )
                current = self._select_for_update(cursor, identity, str(sandbox_instance_id))
                cursor.execute(
                    "UPDATE sandbox_instances SET status='STOPPING',current_run_id=NULL,"
                    "current_worker_id=NULL,fencing_token=fencing_token+1,lease_expires_at=NULL,"
                    "idle_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                    "AND sandbox_instance_id=%s AND ((status IN ('PROVISIONING','RUNNING') "
                    "AND lease_expires_at<=%s) OR (status='RUNNING' AND current_run_id IS NULL "
                    "AND lease_expires_at IS NULL AND idle_expires_at<=%s))",
                    (*self._scope(identity), sandbox_instance_id, now, now),
                )
                if cursor.rowcount == 1:
                    reclaimed.append(
                        self._replace_lease(
                            current,
                            None,
                            None,
                            current.fencing_token + 1,
                            None,
                            status=SandboxInstanceStatus.STOPPING,
                            idle_expires_at=None,
                        )
                    )
        return tuple(reclaimed)

    def mark_stopped(
        self,
        identity: IdentityContext,
        sandbox_instance_id: str,
        *,
        provider_ref: str,
    ) -> SandboxInstance:
        with self._transaction() as (_, cursor):
            current = self._select_for_update(cursor, identity, sandbox_instance_id)
            if current.provider_ref != provider_ref or current.status not in {
                SandboxInstanceStatus.STOPPING,
                SandboxInstanceStatus.FAILED,
                SandboxInstanceStatus.IDLE,
                SandboxInstanceStatus.UNKNOWN,
            }:
                raise DomainError("SANDBOX_STATE_INVALID", "Provider 引用或沙箱状态不匹配")
            cursor.execute(
                "UPDATE sandbox_instances SET status='STOPPED',provider_ref=NULL,current_run_id=NULL,"
                "current_worker_id=NULL,lease_expires_at=NULL,idle_expires_at=NULL "
                "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s",
                (*self._scope(identity), sandbox_instance_id),
            )
            return self._replace_lease(
                current, None, None, current.fencing_token, None,
                status=SandboxInstanceStatus.STOPPED, provider_ref=None, idle_expires_at=None,
            )

    def _select_for_update(
        self, cursor, identity: IdentityContext, sandbox_instance_id: str
    ) -> SandboxInstance:
        cursor.execute(
            f"SELECT {self._COLUMNS} FROM sandbox_instances WHERE platform_id=%s "
            "AND tenant_id=%s AND sandbox_instance_id=%s FOR UPDATE",
            (*self._scope(identity), sandbox_instance_id),
        )
        row = cursor.fetchone()
        if row is None:
            raise DomainError("RESOURCE_NOT_FOUND", "资源不存在", {"resource": "sandbox"})
        return self._from_row(row)

    @staticmethod
    def _from_row(row) -> SandboxInstance:
        return SandboxInstance(
            sandbox_instance_id=str(row[0]),
            platform_id=str(row[1]),
            tenant_id=str(row[2]),
            owner_user_hash=str(row[3]),
            scope_type=str(row[4]),
            scope_key_hash=str(row[5]),
            policy_fingerprint=str(row[6]),
            policy_version=int(row[7]),
            provider_kind=str(row[8]),
            runtime_class=str(row[9]),
            provider_ref=str(row[10]) if row[10] is not None else None,
            status=str(row[11]),
            current_run_id=str(row[12]) if row[12] is not None else None,
            current_worker_id=str(row[13]) if row[13] is not None else None,
            fencing_token=int(row[14]),
            lease_expires_at=_utc(row[15]),
            idle_expires_at=_utc(row[16]),
        )

    @staticmethod
    def _replace_lease(
        current: SandboxInstance,
        run_id: str | None,
        worker_id: str | None,
        fencing_token: int,
        lease_expires_at: datetime | None,
        *,
        status: SandboxInstanceStatus | None = None,
        provider_ref: str | None | object = _KEEP_PROVIDER_REF,
        idle_expires_at: datetime | None = None,
    ) -> SandboxInstance:
        return SandboxInstance(
            sandbox_instance_id=current.sandbox_instance_id,
            platform_id=current.platform_id,
            tenant_id=current.tenant_id,
            owner_user_hash=current.owner_user_hash,
            scope_type=current.scope_type,
            scope_key_hash=current.scope_key_hash,
            policy_fingerprint=current.policy_fingerprint,
            policy_version=current.policy_version,
            provider_kind=current.provider_kind,
            runtime_class=current.runtime_class,
            provider_ref=current.provider_ref if provider_ref is _KEEP_PROVIDER_REF else provider_ref,
            status=status or current.status,
            current_run_id=run_id,
            current_worker_id=worker_id,
            fencing_token=fencing_token,
            lease_expires_at=lease_expires_at,
            idle_expires_at=idle_expires_at,
        )

    @staticmethod
    def _assert_lease(
        current: SandboxInstance,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        now: datetime,
    ) -> None:
        if (
            current.current_run_id != run_id
            or current.current_worker_id != worker_id
            or current.fencing_token != fencing_token
            or current.lease_expires_at is None
            or current.lease_expires_at <= now
        ):
            raise DomainError("SANDBOX_STALE_FENCE", "沙箱租约或 fencing token 已失效")
