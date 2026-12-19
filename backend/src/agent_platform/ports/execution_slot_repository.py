"""跨 Worker 原子维护逐 Run 沙箱槽位租约的存储端口。"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from agent_platform.domain.execution_slot import SandboxExecutionSlotLease
from agent_platform.domain.identity import IdentityContext


class SandboxExecutionSlotRepository(Protocol):
    """所有读写必须同时限定平台与租户，并验证 Run fencing token。"""

    def claim(
        self, identity: IdentityContext, *, sandbox_instance_id: str, run_id: str,
        session_id: str, worker_id: str, max_slots: int, lease_expires_at: datetime,
        owner_user_id: str | None = None,
        authorized_workspace_ids: tuple[str, ...] = (),
    ) -> SandboxExecutionSlotLease | None:
        """按用户总容量和 Session 状态原子领取唯一 Run 槽位。"""
        ...

    def renew(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease,
        *, worker_id: str, fencing_token: int, lease_expires_at: datetime,
    ) -> bool:
        """按租户、Worker 和 fencing token 续租活动槽位。"""
        ...

    def bind_provider_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease,
        *, worker_id: str, fencing_token: int, provider_slot_ref: bytes,
    ) -> bool:
        """仅由当前租约持有者绑定 Provider 的不透明槽位引用。"""
        ...

    def release(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease,
        *, worker_id: str, fencing_token: int,
    ) -> bool:
        """在确认逐 Run 进程树停止后释放槽位额度。"""
        ...

    def release_shared_slot(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str,
        fencing_token: int, idle_expires_at: datetime | None,
    ) -> tuple[str, str | None]:
        """释放槽位并原子检查宿主余量，返回 RUNNING、IDLE 或 STOPPING 与宿主引用。"""
        ...

    def mark_unknown(
        self, identity: IdentityContext, slot: SandboxExecutionSlotLease, *, worker_id: str,
        fencing_token: int,
    ) -> bool:
        """清理结果不确定时隔离槽位并永久保留额度，直到显式回收确认。"""
        ...

    def idle_host_if_empty(
        self, identity: IdentityContext, sandbox_instance_id: str, *, idle_expires_at: datetime | None,
    ) -> tuple[str, str | None]:
        """没有有效槽位时回收启动后未能 claim 的宿主。"""
        ...

    def fence_expired(
        self, now: datetime, *, worker_id: str, limit: int = 100, platform_id: str | None = None,
    ) -> tuple[SandboxExecutionSlotLease, ...]:
        """围栏过期槽位并转交给回收 Worker。"""
        ...

    def personal_active_count(self, identity: IdentityContext, *, owner_user_hash: str) -> int:
        """只统计认证用户当前有效或等待清理的槽位，不暴露其他租户资源。"""
        ...

    def has_active_run(self, identity: IdentityContext, run_id: str) -> bool:
        """确认 Workspace lease 的原持有 Run 已经关联可复用的 Sandbox slot。"""
        ...

    def shared_workspace_lease_allows(
        self, identity: IdentityContext, *, workspace_id: str, owner_run_id: str,
        owner_worker_id: str, sibling_run_id: str, sibling_worker_id: str,
    ) -> bool:
        """确认两个 sibling Run 均在同一 PER_USER SandboxInstance slot group。"""
        ...

    def active_workspace_ids(self, identity: IdentityContext, sandbox_instance_id: str) -> frozenset[str]:
        """列出正在使用或等待清理的 slot 已授权 Workspace，供安全增量同步使用。"""
        ...
