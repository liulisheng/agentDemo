from datetime import UTC, datetime, timedelta

from agent_platform.application.reasoning_debug import InMemoryReasoningDebugRepository
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import ReasoningPayloadIndex, ReasoningPayloadStatus
from agent_platform.infrastructure.reasoning_retention import ReasoningRetentionWorker


class _FakeObjectStore:
    def __init__(self) -> None:
        self.deleted: list[tuple[str, str, str]] = []

    def delete(self, object_ref: str, platform_id: str, tenant_id: str) -> None:
        self.deleted.append((object_ref, platform_id, tenant_id))


def test_retention_worker_deletes_expired_payload_and_keeps_tenant_scope() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    repository = InMemoryReasoningDebugRepository()
    store = _FakeObjectStore()
    audit_events: list[dict[str, object]] = []
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-a",
        run_id="run-a",
        object_ref="object:platform-a:tenant-a:opaque",
        content_sha256="a" * 64,
        size_bytes=10,
        encryption_key_version="v1",
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.AVAILABLE,
        retention_expires_at=now - timedelta(seconds=1),
        created_at=now - timedelta(days=1),
    )
    repository.insert_payload(payload)
    worker = ReasoningRetentionWorker(
        "platform-a",
        "worker-1",
        repository,
        store,
        audit_recorder=lambda identity, event_type, **kwargs: audit_events.append(
            {"identity": identity, "event_type": event_type, **kwargs}
        ),
    )

    assert worker.run_once(now=now) == 1
    assert store.deleted == [(payload.object_ref, "platform-a", "tenant-a")]
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")
    expired = repository.get_payload(identity, "run-a")
    assert expired.status is ReasoningPayloadStatus.EXPIRED
    assert expired.object_ref is None
    assert worker.run_once(now=now) == 0
    assert audit_events[0]["event_type"] == "REASONING_PAYLOAD_EXPIRED"
    assert audit_events[0]["actor_type"] == "SYSTEM"


def test_retention_worker_revokes_access_before_retrying_failed_object_deletion() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    repository = InMemoryReasoningDebugRepository()
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-a",
        run_id="run-a",
        object_ref="object:platform-a:tenant-a:opaque",
        content_sha256="a" * 64,
        size_bytes=10,
        encryption_key_version="v1",
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.AVAILABLE,
        retention_expires_at=now - timedelta(seconds=1),
        created_at=now - timedelta(days=1),
    )
    repository.insert_payload(payload)

    class _FailsOnceObjectStore(_FakeObjectStore):
        failures = 1

        def delete(self, object_ref: str, platform_id: str, tenant_id: str) -> None:
            self.deleted.append((object_ref, platform_id, tenant_id))
            if self.failures:
                self.failures -= 1
                raise OSError("temporary object store failure")

    store = _FailsOnceObjectStore()
    worker = ReasoningRetentionWorker("platform-a", "worker-1", repository, store)
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")

    assert worker.run_once(now=now) == 0
    pending = repository.get_payload(identity, "run-a")
    assert pending.status is ReasoningPayloadStatus.EXPIRED
    assert pending.object_ref == payload.object_ref
    assert worker.run_once(now=now) == 1
    completed = repository.get_payload(identity, "run-a")
    assert completed.status is ReasoningPayloadStatus.EXPIRED
    assert completed.object_ref is None
    assert store.deleted == [
        (payload.object_ref, "platform-a", "tenant-a"),
        (payload.object_ref, "platform-a", "tenant-a"),
    ]
