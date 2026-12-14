from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.application.sandbox_leases import SandboxLeaseService
from agent_platform.domain.common import DomainError
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxProviderKind,
    SandboxReuseScope,
)
from agent_platform.domain.sandbox import sha256_scope_key
from agent_platform.infrastructure.sandbox_repository import InMemorySandboxInstanceRepository


def _reserve(repository, identity, *, user="user-a", scope="conversation-a", run="run-a", now=None,
             user_limit=1, tenant_limit=5):
    instant = now or datetime(2026, 12, 13, tzinfo=UTC)
    return repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, user),
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "conversation", scope),
        policy_fingerprint=sha256_scope_key("policy-v1"),
        policy_version=1,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=run,
        worker_id="worker-1",
        lease_expires_at=instant + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=user_limit,
        max_active_sandboxes_per_tenant=tenant_limit,
        now=instant,
    )


def test_sandbox_lease_is_fenced_and_reuses_healthy_idle_instance():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    first = _reserve(repository, identity, now=now)
    assert first is not None
    running = repository.mark_running(
        identity,
        first.sandbox_instance_id,
        run_id="run-a",
        worker_id="worker-1",
        fencing_token=first.fencing_token,
        provider_ref="container:opaque-1",
        now=now + timedelta(seconds=1),
    )
    idle = repository.release(
        identity,
        first.sandbox_instance_id,
        run_id="run-a",
        worker_id="worker-1",
        fencing_token=running.fencing_token,
        idle_expires_at=now + timedelta(minutes=10),
        now=now + timedelta(seconds=2),
    )
    assert idle.status == "IDLE"
    reused = _reserve(repository, identity, run="run-b", now=now + timedelta(seconds=3))
    assert reused is not None
    assert reused.sandbox_instance_id == first.sandbox_instance_id
    assert reused.provider_ref == "container:opaque-1"
    assert reused.fencing_token == first.fencing_token + 1
    with pytest.raises(DomainError) as error:
        repository.release(
            identity,
            first.sandbox_instance_id,
            run_id="run-a",
            worker_id="worker-1",
            fencing_token=first.fencing_token,
            idle_expires_at=None,
            now=now + timedelta(seconds=4),
        )
    assert error.value.code == "SANDBOX_STALE_FENCE"


def test_sandbox_reservation_enforces_user_and_tenant_active_limits():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    assert _reserve(repository, identity, now=now, user_limit=1) is not None
    assert _reserve(
        repository, identity, scope="conversation-b", run="run-b", now=now, user_limit=1
    ) is None
    assert _reserve(
        repository, identity, user="user-b", scope="conversation-c", run="run-c",
        now=now, user_limit=5, tenant_limit=2,
    ) is not None
    assert _reserve(
        repository, identity, user="user-c", scope="conversation-d", run="run-d",
        now=now, user_limit=5, tenant_limit=2,
    ) is None


def test_expired_idle_instance_is_reclaimed_before_scope_can_be_reused():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    first = _reserve(repository, identity, now=now)
    assert first is not None
    running = repository.mark_running(
        identity, first.sandbox_instance_id, run_id="run-a", worker_id="worker-1",
        fencing_token=first.fencing_token, provider_ref="container:opaque-1",
        now=now + timedelta(seconds=1),
    )
    repository.release(
        identity, first.sandbox_instance_id, run_id="run-a", worker_id="worker-1",
        fencing_token=running.fencing_token, idle_expires_at=now + timedelta(seconds=3),
        now=now + timedelta(seconds=2),
    )
    expired_at = now + timedelta(seconds=4)
    expired = repository.list_expired_idle(expired_at)
    assert len(expired) == 1
    assert expired[0].sandbox_instance_id == first.sandbox_instance_id
    assert _reserve(repository, identity, run="run-b", now=expired_at) is None
    repository.mark_stopped(identity, first.sandbox_instance_id, provider_ref="container:opaque-1")
    recreated = _reserve(repository, identity, run="run-b", now=expired_at)
    assert recreated is not None
    assert recreated.status == "PROVISIONING"
    assert recreated.provider_ref is None


def test_sandbox_instance_is_not_addressable_from_another_tenant():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    other = FakeIdentityProvider().resolve_identity("admin-other")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    instance = _reserve(repository, identity, now=now)
    assert instance is not None
    with pytest.raises(DomainError) as error:
        repository.mark_stopped(other, instance.sandbox_instance_id, provider_ref="container:opaque-1")
    assert error.value.code == "RESOURCE_NOT_FOUND"


def test_sandbox_lease_service_reuses_by_policy_scope_and_destroys_per_run():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    service = SandboxLeaseService(repository, clock=lambda: now)
    per_user = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_USER,
        provider_kind=SandboxProviderKind.DOCKER,
        idle_ttl_seconds=60,
    )
    first = service.acquire(
        identity, per_user, submitted_by_user_id="user-a",
        conversation_id="conversation-a", run_id="run-a", worker_id="worker-1",
    )
    assert first.instance is not None
    running = service.mark_provider_ready(
        identity, first.instance, run_id="run-a", worker_id="worker-1",
        provider_ref="container:opaque-user",
    )
    service.release_after_run(
        identity, per_user, running, run_id="run-a", worker_id="worker-1"
    )
    reused = service.acquire(
        identity, per_user, submitted_by_user_id="user-a",
        conversation_id="conversation-b", run_id="run-b", worker_id="worker-2",
    )
    assert reused.reused is True
    assert reused.instance is not None
    assert reused.instance.sandbox_instance_id == running.sandbox_instance_id

    per_run = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_RUN,
        provider_kind=SandboxProviderKind.DOCKER,
        max_active_sandboxes_per_user=2,
        idle_ttl_seconds=60,
    )
    separate = service.acquire(
        identity, per_run, submitted_by_user_id="user-a",
        conversation_id="conversation-b", run_id="run-c", worker_id="worker-3",
    )
    assert separate.instance is not None
    ready = service.mark_provider_ready(
        identity, separate.instance, run_id="run-c", worker_id="worker-3",
        provider_ref="container:opaque-run",
    )
    stopping = service.release_after_run(
        identity, per_run, ready, run_id="run-c", worker_id="worker-3"
    )
    assert stopping.status == "STOPPING"
    assert stopping.idle_expires_at is None


def test_sandbox_lease_service_returns_queue_reason_when_scope_is_busy():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    service = SandboxLeaseService(InMemorySandboxInstanceRepository())
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_USER,
        provider_kind=SandboxProviderKind.DOCKER,
        max_active_sandboxes_per_user=1,
    )
    first = service.acquire(
        identity, policy, submitted_by_user_id="user-a",
        conversation_id="conversation-a", run_id="run-a", worker_id="worker-1",
    )
    second = service.acquire(
        identity, policy, submitted_by_user_id="user-a",
        conversation_id="conversation-b", run_id="run-b", worker_id="worker-2",
    )
    assert first.instance is not None
    assert second.instance is None
    assert second.queue_reason == "SANDBOX_SCOPE_OR_QUOTA_BUSY"
