"""跨 Worker 协调沙箱复用范围、租约、配额和回收的持久化端口。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from agent_platform.domain.execution_isolation import SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import SandboxInstance


class SandboxInstanceRepository(Protocol):
    """所有方法都必须使用认证租户上下文并校验当前 fencing token。"""

    def personal_usage(
        self, identity: IdentityContext, *, run_ids: tuple[str, ...], now: datetime
    ) -> tuple[int, list[dict[str, Any]], list[dict[str, Any]]]:
        """返回本人占用数、空闲摘要和可确认的排队额度原因。"""
        ...

    def get_instance(self, identity: IdentityContext, sandbox_instance_id: str) -> SandboxInstance | None:
        """按认证租户读取宿主状态，供逐 Run 槽位回收时定位 Provider。"""
        ...

    def claim_idle_for_stop(
        self, identity: IdentityContext, sandbox_instance_id: str, owner_user_hash: str
    ) -> SandboxInstance:
        """原子占有本人 IDLE 实例的停止操作并提升 fencing token。"""
        ...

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
    ) -> SandboxInstance | None: ...

    def activate_shared_host(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, now: datetime, idle_grace_seconds: int = 30,
    ) -> SandboxInstance: ...

    def mark_shared_host_active(self, identity: IdentityContext, sandbox_instance_id: str) -> None:
        """存在有效 slot 后清除启动保护 TTL，避免运行中的宿主被误回收。"""
        ...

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
    ) -> SandboxInstance: ...

    def attach_provider_ref(
        self, identity: IdentityContext, sandbox_instance_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, provider_ref: str, now: datetime,
    ) -> SandboxInstance:
        """持久化已创建的 Provider 句柄，使启动失败的容器可以被过期回收器清理。"""
        ...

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
    ) -> SandboxInstance: ...

    def list_expired_idle(self, now: datetime, *, limit: int = 100) -> tuple[SandboxInstance, ...]: ...

    def reclaim_expired_leases(
        self, now: datetime, *, limit: int = 100
    ) -> tuple[SandboxInstance, ...]: ...

    def mark_stopped(
        self, identity: IdentityContext, sandbox_instance_id: str, *, provider_ref: str
    ) -> SandboxInstance: ...
