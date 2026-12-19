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
        self._concurrency_preferences: dict[tuple[str, str, str], int] = {}
        self._lock = RLock()

    def get_concurrency_preference(self, identity: IdentityContext) -> int:
        """读取认证用户自己的偏好；Fake 仓储同样按平台和租户隔离。"""
        with self._lock:
            return self._concurrency_preferences.get(
                (identity.platform_id, identity.tenant_id, identity.user_id), 1
            )

    def set_concurrency_preference(self, identity: IdentityContext, value: int) -> int:
        """保存用户 1–10 的期望上限；Provider 能力由调用服务另行裁剪。"""
        if not 1 <= value <= 10:
            raise DomainError("INVALID_ARGUMENT", "个人并发上限必须在 1 至 10 之间")
        with self._lock:
            key = (identity.platform_id, identity.tenant_id, identity.user_id)
            self._concurrency_preferences[key] = value
            return value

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
        share_running: bool = False,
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
                if (
                    share_running
                    and scope_type is SandboxReuseScope.PER_USER
                    and existing.status is SandboxInstanceStatus.RUNNING
                    and existing.provider_ref is not None
                    and existing.current_run_id is None
                    and existing.current_worker_id is None
                ):
                    return existing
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

    def attach_provider_ref(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, provider_ref: str, now: datetime,
    ) -> SandboxInstance:
        """启动前保存容器句柄，避免 worker 崩溃后失去回收引用。"""
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.PROVISIONING or not provider_ref.strip():
                raise DomainError("SANDBOX_STATE_INVALID", "只有 PROVISIONING 宿主可绑定 Provider 引用")
            updated = replace(current, provider_ref=provider_ref)
            self._instances[key] = updated
            return updated

    def activate_shared_host(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, now: datetime, idle_grace_seconds: int = 30,
    ) -> SandboxInstance:
        """清除一次性启动租约，使共享宿主后续由逐 Run slot 生命周期管理。"""
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            self._assert_lease(current, run_id, worker_id, fencing_token, now)
            if current.status is not SandboxInstanceStatus.RUNNING or current.provider_ref is None:
                raise DomainError("SANDBOX_STATE_INVALID", "只有健康 RUNNING 实例可以共享")
            updated = replace(
                current, current_run_id=None, current_worker_id=None,
                lease_expires_at=None,
                idle_expires_at=now + timedelta(seconds=max(1, idle_grace_seconds)),
            )
            self._instances[key] = updated
            return updated

    def mark_shared_host_active(self, identity, sandbox_instance_id) -> None:
        """slot claim 成功后取消无 Run 保护期限。"""
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            if current is None or current.status is not SandboxInstanceStatus.RUNNING:
                raise DomainError("SANDBOX_STATE_INVALID", "共享宿主不处于 RUNNING 状态")
            self._instances[key] = replace(current, idle_expires_at=None)

    def reconcile_shared_host(self, identity, sandbox_instance_id, *, idle_expires_at):
        """在调用方持有槽位仓储锁时，将无活动 Run 的共享宿主转为空闲或待回收。"""
        with self._lock:
            key = self._scope(identity, sandbox_instance_id)
            current = self._instances.get(key)
            if current is None or current.status is not SandboxInstanceStatus.RUNNING:
                raise DomainError("SANDBOX_STATE_INVALID", "共享沙箱宿主状态已变化")
            keep_idle = idle_expires_at is not None and idle_expires_at > datetime.now(UTC)
            updated = replace(
                current,
                status=SandboxInstanceStatus.IDLE if keep_idle else SandboxInstanceStatus.STOPPING,
                current_run_id=None,
                current_worker_id=None,
                lease_expires_at=None,
                idle_expires_at=idle_expires_at if keep_idle else None,
            )
            self._instances[key] = updated
            return updated.status.value, updated.provider_ref

    def get_instance(self, identity: IdentityContext, sandbox_instance_id: str):
        """按平台/租户读取宿主状态，仅供同一仓储内的受信调度器校验。"""
        with self._lock:
            return self._instances.get(self._scope(identity, sandbox_instance_id))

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
                and (
                    (value.lease_expires_at is not None and value.lease_expires_at <= now)
                    or (
                        value.status is SandboxInstanceStatus.RUNNING
                        and value.current_run_id is None
                        and value.lease_expires_at is None
                        and value.idle_expires_at is not None
                        and value.idle_expires_at <= now
                    )
                )
            ]
            candidates.sort(key=lambda item: (item.lease_expires_at or item.idle_expires_at or now, item.sandbox_instance_id))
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
