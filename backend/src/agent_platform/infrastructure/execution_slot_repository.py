"""进程内槽位租约仓储；按租户隔离并用于 Fake Provider/确定性测试。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock

from agent_platform.domain.common import generate_database_id
from agent_platform.domain.execution_slot import ExecutionSlotState, SandboxExecutionSlotLease
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.sandbox import sha256_scope_key


class InMemorySandboxExecutionSlotRepository:
    """以单锁模拟数据库原子 claim，UNKNOWN 槽位保留配额直至人工/回收确认。"""

    _ACTIVE = frozenset({
        ExecutionSlotState.PROVISIONING, ExecutionSlotState.RUNNING,
        ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN,
    })

    def __init__(self, sandbox_repository=None) -> None:
        self._slots: dict[tuple[str, str, str], SandboxExecutionSlotLease] = {}
        self._by_run: dict[tuple[str, str, str], tuple[str, str, str]] = {}
        self._slot_owner_hashes: dict[tuple[str, str, str], str] = {}
        self._sandbox_repository = sandbox_repository
        self._lock = RLock()

    @staticmethod
    def _key(identity: IdentityContext, slot_id: str) -> tuple[str, str, str]:
        return identity.platform_id, identity.tenant_id, slot_id

    def claim(self, identity, *, sandbox_instance_id, run_id, session_id, worker_id,
              max_slots, lease_expires_at, owner_user_id=None, authorized_workspace_ids=()):
        """按用户总配额和 Session 单活动约束原子领取，重复调用返回同 Worker 的活动租约。"""
        if not all((sandbox_instance_id, run_id, session_id, worker_id)) or max_slots < 1:
            raise ValueError("slot claim identifiers and max_slots must be valid")
        workspace_ids = tuple(dict.fromkeys(authorized_workspace_ids))
        if len(workspace_ids) != len(tuple(authorized_workspace_ids)) or any(
            not isinstance(value, str) or len(value) != 26
            or any(character not in "abcdefghijklmnopqrstuvwxyz234567" for character in value)
            for value in workspace_ids
        ):
            raise ValueError("authorized workspace identifiers are invalid")
        run_key = (identity.platform_id, identity.tenant_id, run_id)
        slot_owner_user_id = owner_user_id or identity.user_id
        if not slot_owner_user_id.strip():
            raise ValueError("slot owner user id is required")
        owner_user_hash = sha256_scope_key(identity.tenant_id, slot_owner_user_id)
        now = datetime.now(UTC)
        with self._lock:
            if self._sandbox_repository is not None:
                host = self._sandbox_repository.get_instance(identity, sandbox_instance_id)
                if host is None or host.status.value != "RUNNING":
                    return None
            existing_key = self._by_run.get(run_key)
            existing = self._slots.get(existing_key) if existing_key else None
            if existing is not None:
                if existing.state in self._ACTIVE:
                    return existing if existing.worker_id == worker_id else None
                if existing.state is not ExecutionSlotState.STOPPED:
                    return None
            active = [
                slot for slot in self._slots.values()
                if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                and slot.state in self._ACTIVE
                and (slot.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (slot.lease_expires_at is not None and slot.lease_expires_at > now))
                and self._slot_owner_hashes.get(self._key(identity, slot.slot_id)) == owner_user_hash
            ]
            if len(active) >= max_slots or any(
                slot.session_id == session_id and slot.state in self._ACTIVE
                and (slot.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (slot.lease_expires_at is not None and slot.lease_expires_at > now))
                for slot in self._slots.values()
                if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
            ):
                return None
            slot_id = existing.slot_id if existing else generate_database_id()
            token = existing.fencing_token + 1 if existing else 1
            lease = SandboxExecutionSlotLease(
                slot_id, identity.platform_id, identity.tenant_id, sandbox_instance_id,
                run_id, session_id, worker_id, token, ExecutionSlotState.PROVISIONING,
                lease_expires_at, authorized_workspace_ids=workspace_ids,
            )
            key = self._key(identity, slot_id)
            self._slots[key] = lease
            self._by_run[run_key] = key
            self._slot_owner_hashes[key] = owner_user_hash
            if self._sandbox_repository is not None:
                self._sandbox_repository.mark_shared_host_active(identity, sandbox_instance_id)
            return lease

    def renew(self, identity, slot, *, worker_id, fencing_token, lease_expires_at):
        """仅未过期且匹配当前 Worker/令牌的活动槽位可以续租。"""
        key = self._key(identity, slot.slot_id)
        with self._lock:
            current = self._slots.get(key)
            if current is None or current.worker_id != worker_id or current.fencing_token != fencing_token:
                return False
            if current.state not in {ExecutionSlotState.PROVISIONING, ExecutionSlotState.RUNNING}:
                return False
            if current.lease_expires_at is None or current.lease_expires_at <= datetime.now(UTC):
                return False
            self._slots[key] = replace(current, lease_expires_at=lease_expires_at)
            return True

    def bind_provider_slot(self, identity, slot, *, worker_id, fencing_token, provider_slot_ref):
        """绑定 Provider 子槽引用后才允许 Run 进入执行态。"""
        key = self._key(identity, slot.slot_id)
        with self._lock:
            current = self._slots.get(key)
            if current is None or current.worker_id != worker_id or current.fencing_token != fencing_token:
                return False
            if current.state is not ExecutionSlotState.PROVISIONING:
                return False
            self._slots[key] = replace(
                current, state=ExecutionSlotState.RUNNING,
                provider_slot_ref=bytes(provider_slot_ref),
            )
            return True

    def release(self, identity, slot, *, worker_id, fencing_token):
        """清除逐 Run Provider 引用并释放槽位；陈旧令牌不能释放新租约。"""
        key = self._key(identity, slot.slot_id)
        with self._lock:
            current = self._slots.get(key)
            if current is None or current.worker_id != worker_id or current.fencing_token != fencing_token:
                return False
            if current.state not in {
                ExecutionSlotState.PROVISIONING, ExecutionSlotState.RUNNING, ExecutionSlotState.STOPPING,
            }:
                return False
            self._slots[key] = replace(
                current, state=ExecutionSlotState.STOPPED, worker_id=None,
                lease_expires_at=None, provider_slot_ref=None,
            )
            return True

    def release_shared_slot(self, identity, slot, *, worker_id, fencing_token, idle_expires_at):
        """在仓储锁内释放 Run 并检查余量，再更新共享宿主，避免竞态停机。"""
        if self._sandbox_repository is None:
            raise RuntimeError("shared host repository is not configured")
        key = self._key(identity, slot.slot_id)
        with self._lock:
            current = self._slots.get(key)
            if current is None or current.worker_id != worker_id or current.fencing_token != fencing_token:
                raise RuntimeError("execution slot fencing lease is stale")
            self._slots[key] = replace(
                current, state=ExecutionSlotState.STOPPED, worker_id=None,
                lease_expires_at=None, provider_slot_ref=None,
            )
            host = self._sandbox_repository.get_instance(identity, slot.sandbox_instance_id)
            if host is not None and host.status.value == "STOPPED":
                return "STOPPED", None
            now = datetime.now(UTC)
            remaining = any(
                other.platform_id == identity.platform_id and other.tenant_id == identity.tenant_id
                and other.sandbox_instance_id == slot.sandbox_instance_id and other.state in self._ACTIVE
                and (other.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (other.lease_expires_at is not None and other.lease_expires_at > now))
                for other in self._slots.values()
            )
            if remaining:
                host = self._sandbox_repository.get_instance(identity, slot.sandbox_instance_id)
                return "RUNNING", host.provider_ref if host is not None else None
            return self._sandbox_repository.reconcile_shared_host(
                identity, slot.sandbox_instance_id, idle_expires_at=idle_expires_at,
            )

    def mark_unknown(self, identity, slot, *, worker_id, fencing_token):
        """保留未知子进程额度，不能因 lease 到期而自动复用。"""
        key = self._key(identity, slot.slot_id)
        with self._lock:
            current = self._slots.get(key)
            if current is None or current.worker_id != worker_id or current.fencing_token != fencing_token:
                return False
            if current.state not in self._ACTIVE:
                return False
            self._slots[key] = replace(current, state=ExecutionSlotState.UNKNOWN, lease_expires_at=None)
            return True

    def idle_host_if_empty(self, identity, sandbox_instance_id, *, idle_expires_at):
        """启动槽位失败后，在锁内确认没有其他 Run，再将宿主转入 idle/回收态。"""
        if self._sandbox_repository is None:
            raise RuntimeError("shared host repository is not configured")
        with self._lock:
            host = self._sandbox_repository.get_instance(identity, sandbox_instance_id)
            if host is not None and (host.current_run_id is not None or host.current_worker_id is not None):
                return "RUNNING", host.provider_ref
            now = datetime.now(UTC)
            remaining = any(
                slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                and slot.sandbox_instance_id == sandbox_instance_id and slot.state in self._ACTIVE
                and (slot.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (slot.lease_expires_at is not None and slot.lease_expires_at > now))
                for slot in self._slots.values()
            )
            if remaining:
                host = self._sandbox_repository.get_instance(identity, sandbox_instance_id)
                return "RUNNING", host.provider_ref if host is not None else None
            return self._sandbox_repository.reconcile_shared_host(
                identity, sandbox_instance_id, idle_expires_at=idle_expires_at,
            )

    def personal_active_count(self, identity, *, owner_user_hash):
        """按所属用户摘要统计其活动 slot，STOPPING/UNKNOWN 仍占并发额度。"""
        if self._sandbox_repository is None:
            return 0
        now = datetime.now(UTC)
        with self._lock:
            return sum(
                1 for slot in self._slots.values()
                if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                and slot.state in self._ACTIVE
                and (slot.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (slot.lease_expires_at is not None and slot.lease_expires_at > now))
                and (host := self._sandbox_repository.get_instance(identity, slot.sandbox_instance_id)) is not None
                and host.owner_user_hash == owner_user_hash
            )

    def has_active_run(self, identity, run_id):
        """只接受租户范围内仍有效或正在收敛的 slot lease。"""
        now = datetime.now(UTC)
        with self._lock:
            return any(
                slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                and slot.run_id == run_id and slot.state is ExecutionSlotState.RUNNING
                and slot.lease_expires_at is not None and slot.lease_expires_at > now
                for slot in self._slots.values()
            )

    def shared_workspace_lease_allows(
        self, identity, *, workspace_id, owner_run_id, owner_worker_id,
        sibling_run_id, sibling_worker_id,
    ):
        """共享文件 lease 只允许同一宿主内两个仍活动且已授权的 Run。"""
        now = datetime.now(UTC)
        with self._lock:
            owner = next((slot for slot in self._slots.values()
                          if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                          and slot.run_id == owner_run_id and slot.worker_id == owner_worker_id), None)
            sibling = next((slot for slot in self._slots.values()
                            if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                            and slot.run_id == sibling_run_id and slot.worker_id == sibling_worker_id), None)
            if owner is None or sibling is None:
                return False
            valid = lambda slot: (
                slot.state is ExecutionSlotState.RUNNING
                and slot.lease_expires_at is not None and slot.lease_expires_at > now
            )
            return bool(
                valid(owner) and valid(sibling)
                and owner.sandbox_instance_id == sibling.sandbox_instance_id
                and workspace_id in owner.authorized_workspace_ids
                and workspace_id in sibling.authorized_workspace_ids
            )

    def active_workspace_ids(self, identity, sandbox_instance_id):
        """不覆盖其他活动 slot 正在使用的 Workspace 同步视图。"""
        now = datetime.now(UTC)
        with self._lock:
            return frozenset(
                workspace_id
                for slot in self._slots.values()
                if slot.platform_id == identity.platform_id and slot.tenant_id == identity.tenant_id
                and slot.sandbox_instance_id == sandbox_instance_id and slot.state in self._ACTIVE
                and (slot.state in {ExecutionSlotState.STOPPING, ExecutionSlotState.UNKNOWN}
                     or (slot.lease_expires_at is not None and slot.lease_expires_at > now))
                for workspace_id in slot.authorized_workspace_ids
            )

    def fence_expired(
        self, now: datetime, *, worker_id: str = "slot-reclaimer", limit: int = 100,
        platform_id: str | None = None,
    ):
        """仅围栏到期槽位并递增令牌，调用方确认 Provider 清理后再 release。"""
        if not worker_id.strip() or limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        fenced = []
        with self._lock:
            expired = sorted(
                (slot for slot in self._slots.values()
                 if platform_id is None or slot.platform_id == platform_id
                 if slot.state is ExecutionSlotState.UNKNOWN
                 or (
                     slot.state in {ExecutionSlotState.PROVISIONING, ExecutionSlotState.RUNNING}
                     and slot.lease_expires_at is not None and slot.lease_expires_at <= now
                 )),
                key=lambda slot: (slot.lease_expires_at or now, slot.slot_id),
            )[:limit]
            for slot in expired:
                key = (slot.platform_id, slot.tenant_id, slot.slot_id)
                updated = replace(
                    slot, state=ExecutionSlotState.STOPPING, worker_id=worker_id,
                    fencing_token=slot.fencing_token + 1,
                )
                self._slots[key] = updated
                fenced.append(updated)
        return tuple(fenced)
