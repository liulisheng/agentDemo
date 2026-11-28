"""按保留期限清理过期思考链正文，不读取或记录正文内容。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from agent_platform.application.reasoning_debug import ReasoningPayloadRepository
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import ReasoningPayloadStatus
from agent_platform.ports.storage import ObjectStore

logger = logging.getLogger(__name__)


class ReasoningRetentionWorker:
    """重试撤销正文、清理过期对象，并收敛崩溃 Run 遗留的捕获状态。"""

    def __init__(
        self,
        platform_id: str,
        worker_id: str,
        repository: ReasoningPayloadRepository,
        object_store: ObjectStore,
        audit_recorder: Callable[..., object] | None = None,
    ) -> None:
        self.platform_id = platform_id
        self.worker_id = worker_id
        self.repository = repository
        self.object_store = object_store
        self.audit_recorder = audit_recorder

    def run_once(self, *, now: datetime | None = None) -> int:
        current = now or datetime.now(UTC)
        expired = self.repository.list_expired(platform_id=self.platform_id, now=current)
        cleaned = 0
        for payload in expired:
            identity = IdentityContext(
                platform_id=payload.platform_id,
                tenant_id=payload.tenant_id,
                user_id=self.worker_id,
                roles=frozenset(),
                auth_source="worker",
            )
            target_status = (
                ReasoningPayloadStatus.EXPIRED
                if payload.status in {ReasoningPayloadStatus.AVAILABLE, ReasoningPayloadStatus.TRUNCATED}
                else payload.status
            )
            try:
                # 先撤销读取权限；保留终态 + object_ref 作为删除 outbox，失败时下轮可安全重试。
                if payload.status is not target_status:
                    self.repository.update_status(
                        identity,
                        payload.run_id,
                        target_status,
                        deleted_at=current,
                    )
                if payload.object_ref is not None:
                    self.object_store.delete(
                        payload.object_ref,
                        payload.platform_id,
                        payload.tenant_id,
                    )
                    self.repository.clear_object_ref(identity, payload.run_id)
            except Exception as error:  # noqa: BLE001 — 已撤销读取，索引引用供下一轮安全重试
                logger.warning(
                    "思考链过期清理失败 payload_id=%s error_type=%s",
                    payload.payload_id,
                    type(error).__name__,
                )
                continue
            try:
                if self.audit_recorder is not None:
                    event_type = (
                        "REASONING_PAYLOAD_DELETED"
                        if target_status is ReasoningPayloadStatus.DELETED
                        else "REASONING_PAYLOAD_EXPIRED"
                        if target_status is ReasoningPayloadStatus.EXPIRED
                        else "REASONING_PAYLOAD_CLEANED"
                    )
                    self.audit_recorder(
                        identity,
                        event_type,
                        resource_type="run_reasoning",
                        resource_id=payload.run_id,
                        payload={
                            "run_id": payload.run_id,
                            "payload_id": payload.payload_id,
                            "reasoning_status": target_status.value,
                            "outcome": "SUCCESS",
                        },
                        actor_type="SYSTEM",
                    )
            except Exception as error:  # noqa: BLE001 — 清理已完成，审计失败不得恢复正文权限
                logger.warning(
                    "思考链过期审计失败 payload_id=%s error_type=%s",
                    payload.payload_id,
                    type(error).__name__,
                )
            cleaned += 1

        stale_before = current - timedelta(minutes=5)
        stale_captures = self.repository.list_stale_captures(
            platform_id=self.platform_id,
            before=stale_before,
        )
        for payload in stale_captures:
            identity = IdentityContext(
                platform_id=payload.platform_id,
                tenant_id=payload.tenant_id,
                user_id=self.worker_id,
                roles=frozenset(),
                auth_source="worker",
            )
            try:
                updated = self.repository.update_status(
                    identity,
                    payload.run_id,
                    ReasoningPayloadStatus.UNAVAILABLE,
                    expected_status=ReasoningPayloadStatus.CAPTURING,
                )
            except Exception as error:  # noqa: BLE001 — 下一轮继续修复终态 Run 的索引
                logger.warning(
                    "思考链残留捕获状态收敛失败 payload_id=%s error_type=%s",
                    payload.payload_id,
                    type(error).__name__,
                )
                continue
            if not updated:
                continue
            if self.audit_recorder is not None:
                try:
                    self.audit_recorder(
                        identity,
                        "REASONING_CAPTURE_ABANDONED",
                        resource_type="run_reasoning",
                        resource_id=payload.run_id,
                        payload={
                            "run_id": payload.run_id,
                            "payload_id": payload.payload_id,
                            "reasoning_status": ReasoningPayloadStatus.UNAVAILABLE.value,
                            "outcome": "SUCCESS",
                        },
                        actor_type="SYSTEM",
                    )
                except Exception as error:  # noqa: BLE001 — 状态已收敛，不恢复 CAPTURING
                    logger.warning(
                        "思考链残留捕获审计失败 payload_id=%s error_type=%s",
                        payload.payload_id,
                        type(error).__name__,
                    )
            cleaned += 1
        return cleaned
