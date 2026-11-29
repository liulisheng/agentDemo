from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event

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


def test_retention_worker_retries_admin_deletion_without_restoring_access() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    repository = InMemoryReasoningDebugRepository()
    identity = IdentityContext("platform-a", "tenant-a", "admin-1", frozenset({"admin"}))
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-deleted",
        run_id="run-deleted",
        object_ref="object:platform-a:tenant-a:deleted",
        content_sha256="b" * 64,
        size_bytes=12,
        encryption_key_version="v1",
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.AVAILABLE,
        retention_expires_at=now + timedelta(days=7),
        created_at=now,
    )
    repository.insert_payload(payload)
    repository.update_status(identity, payload.run_id, ReasoningPayloadStatus.DELETED, deleted_at=now)

    class _FailsOnceObjectStore(_FakeObjectStore):
        failures = 1

        def delete(self, object_ref: str, platform_id: str, tenant_id: str) -> None:
            self.deleted.append((object_ref, platform_id, tenant_id))
            if self.failures:
                self.failures -= 1
                raise OSError("temporary object store failure")

    store = _FailsOnceObjectStore()
    audit_events: list[dict[str, object]] = []
    worker = ReasoningRetentionWorker(
        "platform-a",
        "worker-1",
        repository,
        store,
        audit_recorder=lambda actor, event_type, **kwargs: audit_events.append(
            {"identity": actor, "event_type": event_type, **kwargs}
        ),
    )
    worker_identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")

    assert worker.run_once(now=now) == 0
    pending = repository.get_payload(worker_identity, payload.run_id)
    assert pending.status is ReasoningPayloadStatus.DELETED
    assert pending.object_ref == payload.object_ref
    assert worker.run_once(now=now) == 1
    completed = repository.get_payload(worker_identity, payload.run_id)
    assert completed.status is ReasoningPayloadStatus.DELETED
    assert completed.object_ref is None
    assert store.deleted == [
        (payload.object_ref, "platform-a", "tenant-a"),
        (payload.object_ref, "platform-a", "tenant-a"),
    ]
    assert [event["event_type"] for event in audit_events] == ["REASONING_PAYLOAD_DELETED"]


def test_retention_worker_cleans_late_upload_attached_to_unavailable_index() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    repository = InMemoryReasoningDebugRepository()
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-late-upload",
        run_id="run-late-upload",
        object_ref="object:platform-a:tenant-a:late-upload",
        content_sha256="d" * 64,
        size_bytes=8,
        encryption_key_version="v1",
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.UNAVAILABLE,
        retention_expires_at=now + timedelta(days=7),
        created_at=now,
    )
    repository.insert_payload(payload)
    store = _FakeObjectStore()
    audit_events: list[dict[str, object]] = []
    worker = ReasoningRetentionWorker(
        "platform-a",
        "worker-1",
        repository,
        store,
        audit_recorder=lambda identity, event_type, **kwargs: audit_events.append(
            {"identity": identity, "event_type": event_type, **kwargs}
        ),
    )
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")

    assert worker.run_once(now=now) == 1
    cleaned = repository.get_payload(identity, payload.run_id)
    assert cleaned.status is ReasoningPayloadStatus.UNAVAILABLE
    assert cleaned.object_ref is None
    assert store.deleted == [(payload.object_ref, "platform-a", "tenant-a")]
    assert audit_events[0]["event_type"] == "REASONING_PAYLOAD_CLEANED"


def test_retention_worker_marks_terminal_runs_with_abandoned_captures_unavailable() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")

    class _TerminalCaptureRepository(InMemoryReasoningDebugRepository):
        def list_stale_captures(self, *, platform_id: str, before: datetime, limit: int = 100):
            payload = self.get_payload(identity, "run-capturing")
            if payload.platform_id == platform_id and payload.status is ReasoningPayloadStatus.CAPTURING and payload.created_at <= before:
                return (payload,)
            return ()

    repository = _TerminalCaptureRepository()
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-capturing",
        run_id="run-capturing",
        object_ref=None,
        content_sha256=None,
        size_bytes=0,
        encryption_key_version=None,
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.CAPTURING,
        retention_expires_at=now + timedelta(days=7),
        created_at=now - timedelta(minutes=10),
    )
    repository.insert_payload(payload)
    worker = ReasoningRetentionWorker("platform-a", "worker-1", repository, _FakeObjectStore())

    assert worker.run_once(now=now) == 1
    assert repository.get_payload(identity, payload.run_id).status is ReasoningPayloadStatus.UNAVAILABLE


def test_stale_capture_cleanup_does_not_override_a_concurrent_completion() -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")

    class _CompletesDuringScanRepository(InMemoryReasoningDebugRepository):
        def list_stale_captures(self, *, platform_id: str, before: datetime, limit: int = 100):
            key = (platform_id, "tenant-a", "run-racing")
            capturing = self._payloads[key]
            completed = replace(
                capturing,
                object_ref="object:platform-a:tenant-a:completed",
                content_sha256="c" * 64,
                size_bytes=20,
                encryption_key_version="v1",
                status=ReasoningPayloadStatus.AVAILABLE,
            )
            self._payloads[key] = completed
            return (capturing,)

    repository = _CompletesDuringScanRepository()
    payload = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-racing",
        run_id="run-racing",
        object_ref=None,
        content_sha256=None,
        size_bytes=0,
        encryption_key_version=None,
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.CAPTURING,
        retention_expires_at=now + timedelta(days=7),
        created_at=now - timedelta(minutes=10),
    )
    repository.insert_payload(payload)
    worker = ReasoningRetentionWorker("platform-a", "worker-1", repository, _FakeObjectStore())

    assert worker.run_once(now=now) == 0
    current = repository.get_payload(identity, payload.run_id)
    assert current.status is ReasoningPayloadStatus.AVAILABLE
    assert current.object_ref == "object:platform-a:tenant-a:completed"


def test_in_memory_capture_cas_is_atomic_with_a_late_upload() -> None:
    identity = IdentityContext("platform-a", "tenant-a", "worker-1", frozenset(), auth_source="worker")
    status_read = Event()
    allow_status_update = Event()
    upload_started = Event()
    upload_finished = Event()

    class _RacingRepository(InMemoryReasoningDebugRepository):
        def get_payload(self, current_identity, run_id):
            payload = super().get_payload(current_identity, run_id)
            if run_id == "run-atomic" and not status_read.is_set():
                status_read.set()
                assert allow_status_update.wait(timeout=3)
            return payload

        def insert_payload(self, payload):
            if payload.run_id == "run-atomic" and payload.status is ReasoningPayloadStatus.AVAILABLE:
                upload_started.set()
            result = super().insert_payload(payload)
            if payload.run_id == "run-atomic" and payload.status is ReasoningPayloadStatus.AVAILABLE:
                upload_finished.set()
            return result

    repository = _RacingRepository()
    capturing = ReasoningPayloadIndex(
        platform_id="platform-a",
        tenant_id="tenant-a",
        payload_id="payload-atomic",
        run_id="run-atomic",
        object_ref=None,
        content_sha256=None,
        size_bytes=0,
        encryption_key_version=None,
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.CAPTURING,
        retention_expires_at=datetime(2026, 12, 5, tzinfo=UTC),
        created_at=datetime(2026, 11, 28, tzinfo=UTC),
    )
    repository.insert_payload(capturing)
    late_payload = replace(
        capturing,
        payload_id="payload-atomic-upload",
        object_ref="object:platform-a:tenant-a:atomic",
        content_sha256="e" * 64,
        size_bytes=12,
        encryption_key_version="v1",
        status=ReasoningPayloadStatus.AVAILABLE,
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        revoke = executor.submit(
            repository.update_status,
            identity,
            capturing.run_id,
            ReasoningPayloadStatus.UNAVAILABLE,
            expected_status=ReasoningPayloadStatus.CAPTURING,
        )
        assert status_read.wait(timeout=3)
        upload = executor.submit(repository.insert_payload, late_payload)
        assert upload_started.wait(timeout=3)
        upload_completed_before_revoke = upload_finished.wait(timeout=0.1)
        allow_status_update.set()
        assert revoke.result(timeout=3) is True
        upload.result(timeout=3)

    current = repository.get_payload(identity, capturing.run_id)
    assert upload_completed_before_revoke is False
    assert current.status is ReasoningPayloadStatus.UNAVAILABLE
    assert current.object_ref == late_payload.object_ref
