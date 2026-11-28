"""按保留期限清理过期思考链正文，不读取或记录正文内容。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from agent_platform.application.reasoning_debug import ReasoningPayloadRepository
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import ReasoningPayloadStatus
from agent_platform.ports.storage import ObjectStore

logger = logging.getLogger(__name__)


class ReasoningRetentionWorker:
    """幂等删除当前平台已过期的正文，并将索引收敛到 EXPIRED。"""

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
            try:
                # 先撤销读取权限；保留 EXPIRED + object_ref 作为删除 outbox，失败时下轮可安全重试。
                if payload.status is not ReasoningPayloadStatus.EXPIRED:
                    self.repository.update_status(
                        identity,
                        payload.run_id,
                        ReasoningPayloadStatus.EXPIRED,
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
                    self.audit_recorder(
                        identity,
                        "REASONING_PAYLOAD_EXPIRED",
                        resource_type="run_reasoning",
                        resource_id=payload.run_id,
                        payload={
                            "run_id": payload.run_id,
                            "payload_id": payload.payload_id,
                            "reasoning_status": ReasoningPayloadStatus.EXPIRED.value,
                            "outcome": "SUCCESS",
                        },
                        actor_type="SYSTEM",
                    )
            except Exception as error:  # noqa: BLE001 — 保留索引用于下轮安全重试
                logger.warning(
                    "思考链过期审计失败 payload_id=%s error_type=%s",
                    payload.payload_id,
                    type(error).__name__,
                )
            cleaned += 1
        return cleaned
