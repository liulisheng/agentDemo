"""思考链策略和正文访问的应用层边界。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock
from typing import Protocol

from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import (
    ReasoningPayloadIndex,
    ReasoningPayloadStatus,
    ReasoningPolicy,
)
from agent_platform.ports.storage import ObjectStore


class ReasoningPolicyRepository(Protocol):
    """策略仓储只负责当前租户的策略读写。"""

    def get_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        ...

    def update_policy(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        ...


class ReasoningPayloadRepository(Protocol):
    """调试正文索引的最小持久化端口。"""

    def insert_payload(self, payload: ReasoningPayloadIndex) -> ReasoningPayloadIndex:
        ...

    def get_payload(self, identity: IdentityContext, run_id: str) -> ReasoningPayloadIndex:
        ...

    def update_status(
        self,
        identity: IdentityContext,
        run_id: str,
        status: ReasoningPayloadStatus,
        *,
        deleted_at: datetime | None = None,
        expected_status: ReasoningPayloadStatus | None = None,
    ) -> bool:
        ...

    def clear_object_ref(self, identity: IdentityContext, run_id: str) -> None:
        """对象删除已排队后清除思考链索引中的可回收引用。"""
        ...

    def list_stale_captures(
        self, *, platform_id: str, before: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        """列出 Run 已终态且长期停留在 CAPTURING 的索引。"""
        ...

    def list_expired(
        self, *, platform_id: str, now: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        ...


class InMemoryReasoningDebugRepository:
    """Fake/单元测试用的租户隔离策略和索引仓储。"""

    def __init__(self) -> None:
        self._policies: dict[tuple[str, str], ReasoningPolicy] = {}
        self._payloads: dict[tuple[str, str, str], ReasoningPayloadIndex] = {}
        self._lock = RLock()

    def get_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        with self._lock:
            return self._policies.get((identity.platform_id, identity.tenant_id), ReasoningPolicy.default())

    def update_policy(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        with self._lock:
            self._policies[(identity.platform_id, identity.tenant_id)] = policy
            return policy

    def insert_payload(self, payload: ReasoningPayloadIndex) -> ReasoningPayloadIndex:
        with self._lock:
            key = (payload.platform_id, payload.tenant_id, payload.run_id)
            existing = self._payloads.get(key)
            if existing is not None and existing.status is not ReasoningPayloadStatus.CAPTURING:
                if (
                    existing.status in {
                        ReasoningPayloadStatus.UNAVAILABLE,
                        ReasoningPayloadStatus.EXPIRED,
                        ReasoningPayloadStatus.DELETED,
                    }
                    and existing.object_ref is None
                    and payload.object_ref is not None
                ):
                    existing = replace(
                        existing,
                        object_ref=payload.object_ref,
                        content_sha256=payload.content_sha256,
                        size_bytes=payload.size_bytes,
                        encryption_key_version=payload.encryption_key_version,
                        retention_expires_at=payload.retention_expires_at,
                    )
                    self._payloads[key] = existing
                return existing
            self._payloads[key] = payload
            return payload

    def get_payload(self, identity: IdentityContext, run_id: str) -> ReasoningPayloadIndex:
        with self._lock:
            try:
                return self._payloads[(identity.platform_id, identity.tenant_id, run_id)]
            except KeyError as error:
                raise DomainError("RESOURCE_NOT_FOUND", "思考链不存在") from error

    def update_status(
        self,
        identity: IdentityContext,
        run_id: str,
        status: ReasoningPayloadStatus,
        *,
        deleted_at: datetime | None = None,
        expected_status: ReasoningPayloadStatus | None = None,
    ) -> bool:
        with self._lock:
            payload = self.get_payload(identity, run_id)
            if expected_status is not None and payload.status is not expected_status:
                return False
            self._payloads[(identity.platform_id, identity.tenant_id, run_id)] = replace(
                payload,
                status=status,
                deleted_at=(deleted_at or datetime.now(UTC))
                if status in {ReasoningPayloadStatus.EXPIRED, ReasoningPayloadStatus.DELETED}
                else None,
            )
            return True

    def clear_object_ref(self, identity: IdentityContext, run_id: str) -> None:
        with self._lock:
            payload = self.get_payload(identity, run_id)
            if payload.status not in {
                ReasoningPayloadStatus.UNAVAILABLE,
                ReasoningPayloadStatus.EXPIRED,
                ReasoningPayloadStatus.DELETED,
            }:
                raise DomainError("INVALID_STATE", "只能清除已撤销思考链的对象引用")
            self._payloads[(identity.platform_id, identity.tenant_id, run_id)] = replace(
                payload,
                object_ref=None,
            )

    def list_expired(
        self, *, platform_id: str, now: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        if not 1 <= limit <= 500:
            raise ValueError("reasoning cleanup limit must be between 1 and 500")
        with self._lock:
            rows = tuple(
                payload
                for payload in self._payloads.values()
                if payload.platform_id == platform_id
                and (
                    (
                        payload.status in {ReasoningPayloadStatus.AVAILABLE, ReasoningPayloadStatus.TRUNCATED}
                        and payload.retention_expires_at is not None
                        and payload.retention_expires_at <= now
                    )
                    or (
                        payload.status in {
                            ReasoningPayloadStatus.UNAVAILABLE,
                            ReasoningPayloadStatus.EXPIRED,
                            ReasoningPayloadStatus.DELETED,
                        }
                        and payload.object_ref is not None
                    )
                )
            )
            return tuple(sorted(rows, key=lambda payload: payload.retention_expires_at or now)[:limit])

    def list_stale_captures(
        self, *, platform_id: str, before: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        # Fake 仓储不保存 Run 生命周期；生产状态收敛由 MySQL 查询关联终态 Run 完成。
        if not 1 <= limit <= 500:
            raise ValueError("reasoning cleanup limit must be between 1 and 500")
        return ()


def require_reasoning_admin(identity: IdentityContext) -> None:
    """策略和调试正文属于租户管理能力，普通成员不能通过前端隐藏绕过。"""

    if not {"owner", "admin"}.intersection(identity.roles):
        raise DomainError("FORBIDDEN", "需要租户管理员权限")


class ReasoningPolicyService:
    """校验租户策略和加密存储边界，再委托仓储保存。"""

    def __init__(self, repository: ReasoningPolicyRepository, object_store: ObjectStore | None) -> None:
        self.repository = repository
        self.object_store = object_store

    def get(self, identity: IdentityContext) -> ReasoningPolicy:
        return self.repository.get_policy(identity)

    def update(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        require_reasoning_admin(identity)
        if policy.enabled and not bool(getattr(self.object_store, "encryption_enabled", False)):
            raise DomainError("OBJECT_ENCRYPTION_REQUIRED", "启用思考链保存前必须配置加密对象存储")
        return self.repository.update_policy(identity, policy)
