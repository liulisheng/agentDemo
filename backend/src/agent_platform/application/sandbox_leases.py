"""按执行策略领取、复用和释放租户沙箱实例租约。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance, sandbox_scope_hash, sha256_scope_key
from agent_platform.ports.sandbox_provider import (
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProvider,
)
from agent_platform.ports.sandbox_repository import SandboxInstanceRepository
from agent_platform.ports.runtime import RuntimeWorkspaceAccess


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
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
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
            max_active_sandboxes_per_user=policy.max_active_sandboxes_per_user,
            max_active_sandboxes_per_tenant=policy.max_active_sandboxes_per_tenant,
            now=now,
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
