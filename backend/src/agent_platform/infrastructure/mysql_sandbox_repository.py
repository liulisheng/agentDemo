"""MySQL 沙箱租约仓储，使用租户行锁原子维护并发额度和 scope 排队。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.execution_isolation import SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance, SandboxInstanceStatus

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

    @staticmethod
    def _scope(identity: IdentityContext) -> tuple[str, str]:
        return identity.platform_id, identity.tenant_id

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
                "((status='IDLE' AND idle_expires_at<=%s) OR status IN ('STOPPING','UNKNOWN')) "
                "ORDER BY COALESCE(idle_expires_at,updated_at),sandbox_instance_id LIMIT %s",
                (now, limit),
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
                "WHERE status IN ('PROVISIONING','RUNNING') AND lease_expires_at<=%s "
                "ORDER BY lease_expires_at,sandbox_instance_id LIMIT %s FOR UPDATE SKIP LOCKED",
                (now, limit),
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
                    "AND sandbox_instance_id=%s AND status IN ('PROVISIONING','RUNNING') "
                    "AND lease_expires_at<=%s",
                    (*self._scope(identity), sandbox_instance_id, now),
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
