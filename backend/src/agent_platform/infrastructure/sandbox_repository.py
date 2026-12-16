"""进程内沙箱实例仓储；仅供 Fake 模式和确定性测试使用。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import RLock

from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.execution_isolation import SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance, SandboxInstanceStatus, sha256_scope_key


class InMemorySandboxInstanceRepository:
    """Fake 仓储按租户隔离，并与 MySQL 实现保持同一租约语义。"""

    _ACTIVE = frozenset(
        {
            SandboxInstanceStatus.PROVISIONING,
            SandboxInstanceStatus.RUNNING,
            SandboxInstanceStatus.IDLE,
            SandboxInstanceStatus.STOPPING,
            SandboxInstanceStatus.UNKNOWN,
        }
    )

    def __init__(self) -> None:
        self._instances: dict[tuple[str, str, str], SandboxInstance] = {}
        self._by_scope: dict[tuple[str, str, str, str, str], str] = {}
        self._lock = RLock()

    @staticmethod
    def _scope(identity: IdentityContext, sandbox_instance_id: str) -> tuple[str, str, str]:
        return identity.platform_id, identity.tenant_id, sandbox_instance_id

    def personal_usage(self, identity: IdentityContext, *, run_ids: tuple[str, ...], now: datetime):
        """内存模式提供本人占用和空闲摘要；无持久审计时不推断来源。"""
        owner = sha256_scope_key(identity.tenant_id, identity.user_id)
        with self._lock:
            owned = [
                item for item in self._instances.values()
                if item.platform_id == identity.platform_id and item.tenant_id == identity.tenant_id
                and item.owner_user_hash == owner and item.status in self._ACTIVE
            ]
            idle = [
                {"id": item.sandbox_instance_id, "scope_type": item.scope_type.value,
                 "expires_at": item.idle_expires_at, "conversation_id": None, "employee_id": None}
                for item in owned if item.status is SandboxInstanceStatus.IDLE
            ]
        return len(owned), idle, []

    def claim_idle_for_stop(self, identity: IdentityContext, sandbox_instance_id: str, owner_user_hash: str):
        """在锁内将本人的 IDLE 实例切换为 STOPPING。"""
        key = self._scope(identity, sandbox_instance_id)
        with self._lock:
            current = self._instances.get(key)
            if current is None or current.owner_user_hash != owner_user_hash:
                raise DomainError("RESOURCE_NOT_FOUND", "空闲沙箱不存在")
            if current.status is not SandboxInstanceStatus.IDLE:
                raise DomainError("INVALID_STATE", "沙箱已被复用或正在回收")
            updated = replace(
                current, status=SandboxInstanceStatus.STOPPING,
                fencing_token=current.fencing_token + 1, current_worker_id="owner-stop",
                lease_expires_at=datetime.now(UTC) + timedelta(seconds=120), idle_expires_at=None,
            )
            self._instances[key] = updated
            return updated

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
        key = (
            identity.platform_id,
            identity.tenant_id,
            scope_type.value,
            scope_key_hash,
            policy_fingerprint,
        )
        with self._lock:
            existing_id = self._by_scope.get(key)
            existing = (
                self._instances.get(self._scope(identity, existing_id))
                if existing_id is not None
                else None
            )
            if existing is not None:
                if existing.status is SandboxInstanceStatus.IDLE:
                    if existing.idle_expires_at is None or existing.idle_expires_at <= now:
                        return None
                    if existing.provider_ref is None:
                        raise DomainError("SANDBOX_STATE_INVALID", "空闲沙箱缺少 Provider 引用")
                    claimed = replace(
                        existing,
                        status=SandboxInstanceStatus.RUNNING,
                        current_run_id=run_id,
                        current_worker_id=worker_id,
                        fencing_token=existing.fencing_token + 1,
                        lease_expires_at=lease_expires_at,
                        idle_expires_at=None,
                    )
                    self._instances[self._scope(identity, existing.sandbox_instance_id)] = claimed
                    return claimed
                if existing.status in {
                    SandboxInstanceStatus.STOPPED,
                    SandboxInstanceStatus.FAILED,
                }:
                    claimed = replace(
                        existing,
                        status=SandboxInstanceStatus.PROVISIONING,
                        provider_ref=None,
                        current_run_id=run_id,
                        current_worker_id=worker_id,
                        fencing_token=existing.fencing_token + 1,
                        lease_expires_at=lease_expires_at,
                        idle_expires_at=None,
                    )
                    self._instances[self._scope(identity, existing.sandbox_instance_id)] = claimed
                    return claimed
                return None

            tenant_active = [
                value
                for (platform_id, tenant_id, _), value in self._instances.items()
                if (platform_id, tenant_id) == (identity.platform_id, identity.tenant_id)
                and value.status in self._ACTIVE
            ]
            user_active = [value for value in tenant_active if value.owner_user_hash == owner_user_hash]
            if (
                len(tenant_active) >= max_active_sandboxes_per_tenant
                or len(user_active) >= max_active_sandboxes_per_user
            ):
                return None
            instance = SandboxInstance(
                sandbox_instance_id=generate_database_id(),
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
            self._instances[self._scope(identity, instance.sandbox_instance_id)] = instance
            self._by_scope[key] = instance.sandbox_instance_id
            return instance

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
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.PROVISIONING:
                raise DomainError("SANDBOX_STATE_INVALID", "只有 PROVISIONING 实例可以启动")
            if not provider_ref.strip():
                raise DomainError("SANDBOX_STATE_INVALID", "Provider opaque 引用不能为空")
            updated = replace(
                current,
                status=SandboxInstanceStatus.RUNNING,
                provider_ref=provider_ref,
            )
            self._instances[key] = updated
            return updated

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
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.RUNNING:
                raise DomainError("SANDBOX_STATE_INVALID", "只有 RUNNING 实例可以释放")
            keep_idle = idle_expires_at is not None and idle_expires_at > now
            updated = replace(
                current,
                status=(
                    SandboxInstanceStatus.IDLE
                    if keep_idle
                    else SandboxInstanceStatus.STOPPING
                ),
                current_run_id=None,
                current_worker_id=None,
                lease_expires_at=None,
                idle_expires_at=idle_expires_at if keep_idle else None,
            )
            self._instances[key] = updated
            return updated

    def list_expired_idle(self, now: datetime, *, limit: int = 100) -> tuple[SandboxInstance, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._lock:
            values = [
                value
                for value in self._instances.values()
                if (
                    value.status is SandboxInstanceStatus.IDLE
                    and value.idle_expires_at is not None
                    and value.idle_expires_at <= now
                )
                or (
                    value.status is SandboxInstanceStatus.STOPPING
                    and (value.current_worker_id is None or value.lease_expires_at is None or value.lease_expires_at <= now)
                )
                or value.status is SandboxInstanceStatus.UNKNOWN
            ]
            values.sort(key=lambda item: (item.idle_expires_at or now, item.sandbox_instance_id))
            return tuple(values[:limit])

    def reclaim_expired_leases(
        self, now: datetime, *, limit: int = 100
    ) -> tuple[SandboxInstance, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._lock:
            candidates = [
                value
                for value in self._instances.values()
                if value.status in {
                    SandboxInstanceStatus.PROVISIONING,
                    SandboxInstanceStatus.RUNNING,
                }
                and value.lease_expires_at is not None
                and value.lease_expires_at <= now
            ]
            candidates.sort(key=lambda item: (item.lease_expires_at, item.sandbox_instance_id))
            updated: list[SandboxInstance] = []
            for current in candidates[:limit]:
                value = replace(
                    current,
                    status=SandboxInstanceStatus.STOPPING,
                    current_run_id=None,
                    current_worker_id=None,
                    fencing_token=current.fencing_token + 1,
                    lease_expires_at=None,
                    idle_expires_at=None,
                )
                self._instances[self._scope(
                    IdentityContext(
                        current.platform_id,
                        current.tenant_id,
                        "sandbox-reclaimer",
                        frozenset(),
                        auth_source="worker",
                    ),
                    current.sandbox_instance_id,
                )] = value
                updated.append(value)
            return tuple(updated)

    def mark_stopped(
        self,
        identity: IdentityContext,
        sandbox_instance_id: str,
        *,
        provider_ref: str,
    ) -> SandboxInstance:
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            if current is None or current.provider_ref != provider_ref:
                raise DomainError("RESOURCE_NOT_FOUND", "沙箱实例不存在")
            if current.status not in {
                SandboxInstanceStatus.STOPPING,
                SandboxInstanceStatus.FAILED,
                SandboxInstanceStatus.IDLE,
                SandboxInstanceStatus.UNKNOWN,
            }:
                raise DomainError("SANDBOX_STATE_INVALID", "当前状态不能确认销毁")
            updated = replace(
                current,
                status=SandboxInstanceStatus.STOPPED,
                provider_ref=None,
                current_run_id=None,
                current_worker_id=None,
                lease_expires_at=None,
                idle_expires_at=None,
            )
            self._instances[key] = updated
            return updated

    @staticmethod
    def _assert_lease(
        current: SandboxInstance | None,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        now: datetime,
    ) -> None:
        if (
            current is None
            or current.current_run_id != run_id
            or current.current_worker_id != worker_id
            or current.fencing_token != fencing_token
            or current.lease_expires_at is None
            or current.lease_expires_at <= now
        ):
            raise DomainError("SANDBOX_STALE_FENCE", "沙箱租约或 fencing token 已失效")
