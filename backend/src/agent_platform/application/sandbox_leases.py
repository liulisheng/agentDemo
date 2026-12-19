"""按执行策略领取、复用和释放租户沙箱实例租约。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxReuseScope
from agent_platform.domain.execution_slot import SandboxExecutionSlotLease
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance, sandbox_scope_hash, sha256_scope_key
from agent_platform.ports.execution_slot_repository import SandboxExecutionSlotRepository
from agent_platform.ports.runtime import RuntimeWorkspaceAccess
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProvider,
)
from agent_platform.ports.sandbox_repository import SandboxInstanceRepository


@dataclass(frozen=True, slots=True)
class SandboxLeaseGrant:
    """Worker 持有的一次沙箱实例租约；queue_reason 非空时不含实例。"""

    instance: SandboxInstance | None
    reused: bool
    queue_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PreparedSandboxExecution:
    """Worker 已持有的 Provider 与实例租约，交给 Run Runtime 执行适配器。"""

    instance: SandboxInstance
    provider: SandboxProvider
    handle: SandboxHandle
    workspace_lease: object | None = None
    workspace_leases: tuple[object, ...] = ()
    authorized_workspaces: tuple[RuntimeWorkspaceAccess, ...] = ()
    reused: bool = False
    launch_spec: SandboxLaunchSpec | None = None
    slot_lease: SandboxExecutionSlotLease | None = None
    execution_slot: SandboxExecutionSlot | None = None


@dataclass(frozen=True, slots=True)
class SandboxPreparation:
    """无沙箱、已准备或需排队三态，避免把 None 当成宿主执行回退。"""

    sandbox_required: bool
    prepared: PreparedSandboxExecution | None = None
    queue_reason: str | None = None


class SandboxLeaseService:
    """把用户 scope、Conversation scope 和 Run scope 转成租户内摘要租约键。"""

    def __init__(
        self,
        repository: SandboxInstanceRepository,
        *,
        slot_repository: SandboxExecutionSlotRepository | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.slot_repository = slot_repository
        self._clock = clock or (lambda: datetime.now(UTC))

    @staticmethod
    def _policy_fingerprint(policy: ExecutionIsolationPolicy) -> str:
        stable = json.dumps(policy.to_mapping(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(stable.encode("utf-8")).hexdigest()

    def acquire(
        self,
        identity: IdentityContext,
        policy: ExecutionIsolationPolicy,
        *,
        submitted_by_user_id: str,
        conversation_id: str | None,
        run_id: str,
        worker_id: str,
        provider_kind: str | None = None,
        share_running: bool = False,
    ) -> SandboxLeaseGrant:
        """领取或复用实例；scope/配额冲突返回排队原因而不启动 Runtime。"""
        if not submitted_by_user_id.strip() or not run_id.strip() or not worker_id.strip():
            raise ValueError("sandbox lease requires user, Run and Worker identifiers")
        now = self._clock()
        selected_provider_kind = provider_kind or policy.provider_kind.value
        if selected_provider_kind == "AUTO":
            raise ValueError("SandboxLeaseService requires a resolved concrete Provider kind")
        instance = self.repository.reserve(
            identity,
            owner_user_hash=sha256_scope_key(identity.tenant_id, submitted_by_user_id),
            scope_type=policy.reuse_scope,
            scope_key_hash=sandbox_scope_hash(
                policy,
                tenant_id=identity.tenant_id,
                user_id=submitted_by_user_id,
                conversation_id=conversation_id,
                run_id=run_id,
            ),
            policy_fingerprint=self._policy_fingerprint(policy),
            policy_version=policy.version,
            provider_kind=selected_provider_kind,
            runtime_class=policy.runtime_class,
            run_id=run_id,
            worker_id=worker_id,
            lease_expires_at=now + timedelta(seconds=policy.max_execution_seconds + 30),
            idle_ttl_seconds=policy.idle_ttl_seconds,
            # PER_USER 并发组只允许一个宿主；策略不匹配时排队，不能另起容器绕开单宿主语义。
            max_active_sandboxes_per_user=(
                1 if share_running and policy.reuse_scope is SandboxReuseScope.PER_USER
                else policy.max_active_sandboxes_per_user
            ),
            max_active_sandboxes_per_tenant=policy.max_active_sandboxes_per_tenant,
            now=now,
            share_running=share_running,
        )
        if instance is None:
            return SandboxLeaseGrant(None, reused=False, queue_reason="SANDBOX_SCOPE_OR_QUOTA_BUSY")
        return SandboxLeaseGrant(
            instance,
            reused=instance.provider_ref is not None and instance.status.value == "RUNNING",
        )

    def mark_provider_ready(
        self,
        identity: IdentityContext,
        instance: SandboxInstance,
        *,
        run_id: str,
        worker_id: str,
        provider_ref: str,
    ) -> SandboxInstance:
        """容器创建后以当前 fencing token 完成租约状态迁移。"""
        return self.repository.mark_running(
            identity,
            instance.sandbox_instance_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=instance.fencing_token,
            provider_ref=provider_ref,
            now=self._clock(),
        )

    def attach_provider_ref(
        self, identity: IdentityContext, instance: SandboxInstance, *, run_id: str,
        worker_id: str, provider_ref: str,
    ) -> SandboxInstance:
        """在 Provider 容器创建后立即保存句柄，保证启动失败仍可回收。"""
        return self.repository.attach_provider_ref(
            identity, instance.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=instance.fencing_token, provider_ref=provider_ref, now=self._clock(),
        )

    def release_after_run(
        self,
        identity: IdentityContext,
        policy: ExecutionIsolationPolicy,
        instance: SandboxInstance,
        *,
        run_id: str,
        worker_id: str,
    ) -> SandboxInstance:
        """释放 Run 租约；PER_RUN 或 TTL=0 进入 STOPPING，其他实例空闲保留。"""
        now = self._clock()
        idle_expiry = (
            now + timedelta(seconds=policy.idle_ttl_seconds)
            if policy.reuse_scope is not SandboxReuseScope.PER_RUN
            and policy.idle_ttl_seconds > 0
            else None
        )
        return self.repository.release(
            identity,
            instance.sandbox_instance_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=instance.fencing_token,
            idle_expires_at=idle_expiry,
            now=now,
        )

    def activate_shared_host(
        self, identity: IdentityContext, instance: SandboxInstance, *, run_id: str, worker_id: str,
        idle_grace_seconds: int = 30,
    ) -> SandboxInstance:
        """把宿主从启动 Run 租约切换到逐 Run slot 生命周期。"""
        return self.repository.activate_shared_host(
            identity, instance.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=instance.fencing_token, now=self._clock(),
            idle_grace_seconds=idle_grace_seconds,
        )

    def claim_execution_slot(
        self, identity: IdentityContext, instance: SandboxInstance, *, run_id: str,
        session_id: str, worker_id: str, owner_user_id: str, max_slots: int, lease_seconds: int,
        authorized_workspace_ids: tuple[str, ...] = (),
    ) -> SandboxExecutionSlotLease | None:
        """在宿主 RUNNING 后领取独立 Run fencing lease。"""
        if self.slot_repository is None:
            raise RuntimeError("Sandbox execution slot repository is not configured")
        return self.slot_repository.claim(
            identity,
            sandbox_instance_id=instance.sandbox_instance_id,
            run_id=run_id,
            session_id=session_id,
            worker_id=worker_id,
            max_slots=max_slots,
            lease_expires_at=self._clock() + timedelta(seconds=lease_seconds),
            owner_user_id=owner_user_id,
            authorized_workspace_ids=authorized_workspace_ids,
        )

    def bind_execution_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str,
        provider_slot_ref: str,
    ) -> bool:
        """确认 Provider 子进程已创建后绑定 opaque ref。"""
        if self.slot_repository is None:
            return False
        return self.slot_repository.bind_provider_slot(
            identity, slot, worker_id=worker_id, fencing_token=slot.fencing_token,
            provider_slot_ref=provider_slot_ref.encode("utf-8"),
        )

    def renew_execution_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str,
        lease_seconds: int,
    ) -> bool:
        """在 Run Worker 心跳时续租同一个 slot fencing token。"""
        if self.slot_repository is None:
            return False
        return self.slot_repository.renew(
            identity, slot, worker_id=worker_id, fencing_token=slot.fencing_token,
            lease_expires_at=self._clock() + timedelta(seconds=lease_seconds),
        )

    def release_execution_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str,
        idle_ttl_seconds: int,
    ) -> tuple[str, str | None]:
        """回收当前 Run 后按剩余 slot 数决定宿主继续运行、空闲或销毁。"""
        if self.slot_repository is None:
            raise RuntimeError("Sandbox execution slot repository is not configured")
        expiry = (
            self._clock() + timedelta(seconds=idle_ttl_seconds)
            if idle_ttl_seconds > 0 else None
        )
        return self.slot_repository.release_shared_slot(
            identity, slot, worker_id=worker_id, fencing_token=slot.fencing_token,
            idle_expires_at=expiry,
        )

    def abandon_execution_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str
    ) -> bool:
        """Provider 清理不确定时围栏槽位并保留配额。"""
        return bool(self.slot_repository) and self.slot_repository.mark_unknown(
            identity, slot, worker_id=worker_id, fencing_token=slot.fencing_token,
        )

    def idle_shared_host_if_empty(
        self, identity: IdentityContext, sandbox_instance_id: str, *, idle_ttl_seconds: int
    ) -> tuple[str, str | None]:
        """释放空槽位的共享宿主，避免槽位 claim 冲突留下 RUNNING 空实例。"""
        if self.slot_repository is None:
            raise RuntimeError("Sandbox execution slot repository is not configured")
        expiry = self._clock() + timedelta(seconds=idle_ttl_seconds) if idle_ttl_seconds > 0 else None
        return self.slot_repository.idle_host_if_empty(
            identity, sandbox_instance_id, idle_expires_at=expiry,
        )

    def fence_expired_execution_slots(
        self, *, platform_id: str | None = None, worker_id: str, limit: int = 100
    ) -> tuple[SandboxExecutionSlotLease, ...]:
        """Fence 已失租子进程并转交当前回收 Worker，拒绝迟到 Run 写入。"""
        if self.slot_repository is None:
            return ()
        return self.slot_repository.fence_expired(
            now=self._clock(), worker_id=worker_id, limit=limit, platform_id=platform_id,
        )

    def active_workspace_ids(
        self, identity: IdentityContext, sandbox_instance_id: str
    ) -> frozenset[str]:
        """返回同宿主活动 slot 的 Workspace 并集，禁止同步覆盖正在写入的目录。"""
        if self.slot_repository is None:
            return frozenset()
        return self.slot_repository.active_workspace_ids(identity, sandbox_instance_id)

    def expired_idle(self, *, limit: int = 100) -> tuple[SandboxInstance, ...]:
        return self.repository.list_expired_idle(self._clock(), limit=limit)

    def reclaim_expired_leases(self, *, limit: int = 100) -> tuple[SandboxInstance, ...]:
        return self.repository.reclaim_expired_leases(self._clock(), limit=limit)

    def mark_stopped(
        self, identity: IdentityContext, instance: SandboxInstance
    ) -> SandboxInstance:
        if instance.provider_ref is None:
            raise ValueError("cannot confirm stop without an opaque Provider reference")
        return self.repository.mark_stopped(
            identity, instance.sandbox_instance_id, provider_ref=instance.provider_ref
        )
