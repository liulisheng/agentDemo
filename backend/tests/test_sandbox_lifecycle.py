from datetime import UTC, datetime, timedelta

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.adapters.sandbox.fake import FakeSandboxProvider
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.sandbox_leases import SandboxLeaseService
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxProviderKind,
    SandboxReuseScope,
)
from agent_platform.domain.observability import RunRecord, RunSnapshot
from agent_platform.domain.sandbox import SandboxInstanceStatus
from agent_platform.infrastructure.sandbox_repository import InMemorySandboxInstanceRepository
from agent_platform.ports.sandbox_provider import SandboxProviderState


def test_idle_sandbox_is_reused_until_ttl_then_reclaimed():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    now = datetime(2026, 12, 13, tzinfo=UTC)
    repository = InMemorySandboxInstanceRepository()
    leases = SandboxLeaseService(repository, clock=lambda: now)
    provider = FakeSandboxProvider()
    providers = SandboxProviderRegistry([provider])
    control_plane = ControlPlaneService(
        CatalogService(InMemoryCatalogRepository()),
        FakeRuntimeAdapter(),
        sandbox_lease_service=leases,
        sandbox_provider_registry=providers,
    )
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_CONVERSATION,
        provider_kind=SandboxProviderKind.AUTO,
        idle_ttl_seconds=30,
    )
    snapshot = RunSnapshot(
        employee_id="employee-a",
        employee_version=1,
        skill_version_ids=(),
        tool_version_ids=(),
        execution_profile_id="profile-a",
        conversation_id="conversation-a",
        execution_isolation_policy=policy,
    )
    run = RunRecord(
        run_id="run-a",
        session_id="session-a",
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        trace_id="trace-a",
        prompt_digest="a" * 64,
        snapshot=snapshot,
        status=RuntimeStatus.QUEUED,
        submitted_by_user_id=identity.user_id,
    )
    worker = FakeIdentityProvider().resolve_identity("admin-local")
    worker = type(worker)(
        worker.platform_id,
        worker.tenant_id,
        "worker-a",
        frozenset(),
        auth_source="worker",
    )
    preparation = control_plane.prepare_claimed_sandbox(
        worker, run, worker_id="worker-a"
    )
    assert preparation.prepared is not None
    audit_events = control_plane.catalog.repository.audit_events
    provision_event = next(
        event for event in audit_events if event.event_type == "SANDBOX_INSTANCE_PROVISIONED"
    )
    assert provision_event.payload["worker_id"] == "worker-a"
    assert provision_event.payload["policy_version"] == policy.version
    assert "prompt" not in provision_event.payload
    assert "secret" not in str(provision_event.payload).lower()
    assert "/Users/" not in str(provision_event.payload)
    first_instance_id = preparation.prepared.instance.sandbox_instance_id
    first_handle = preparation.prepared.handle
    control_plane.release_prepared_sandbox(
        worker, run, worker_id="worker-a", prepared=preparation.prepared
    )
    assert provider.inspect(first_handle) is SandboxProviderState.RUNNING

    reused_run = RunRecord(
        run_id="run-b",
        session_id="session-a",
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        trace_id="trace-a",
        prompt_digest="b" * 64,
        snapshot=snapshot,
        status=RuntimeStatus.QUEUED,
        submitted_by_user_id=identity.user_id,
    )
    reused = control_plane.prepare_claimed_sandbox(
        worker, reused_run, worker_id="worker-a"
    )
    assert reused.prepared is not None
    assert reused.prepared.instance.sandbox_instance_id == first_instance_id
    control_plane.release_prepared_sandbox(
        worker, reused_run, worker_id="worker-a", prepared=reused.prepared
    )

    now = now + timedelta(seconds=31)
    assert control_plane.reclaim_expired_sandboxes() == 1
    assert provider.inspect(first_handle) is SandboxProviderState.UNKNOWN
    reclaim_event = next(
        event for event in audit_events if event.event_type == "SANDBOX_INSTANCE_RECLAIMED"
    )
    assert reclaim_event.payload["policy_version"] == policy.version
    stopped = repository.list_expired_idle(now)
    assert not stopped


def test_per_run_sandbox_is_destroyed_immediately_even_when_idle_ttl_is_set():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    provider = FakeSandboxProvider()
    control_plane = ControlPlaneService(
        CatalogService(InMemoryCatalogRepository()),
        FakeRuntimeAdapter(),
        sandbox_lease_service=SandboxLeaseService(repository),
        sandbox_provider_registry=SandboxProviderRegistry([provider]),
    )
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_RUN,
        provider_kind=SandboxProviderKind.AUTO,
        idle_ttl_seconds=300,
    )
    run = RunRecord(
        run_id="run-per-run",
        session_id="session-a",
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        trace_id="trace-a",
        prompt_digest="c" * 64,
        snapshot=RunSnapshot(
            employee_id="employee-a",
            employee_version=1,
            skill_version_ids=(),
            tool_version_ids=(),
            execution_profile_id="profile-a",
            conversation_id="conversation-a",
            execution_isolation_policy=policy,
        ),
        status=RuntimeStatus.QUEUED,
        submitted_by_user_id=identity.user_id,
    )
    worker = type(identity)(
        identity.platform_id, identity.tenant_id, "worker-a", frozenset(), auth_source="worker"
    )
    preparation = control_plane.prepare_claimed_sandbox(worker, run, worker_id="worker-a")
    assert preparation.prepared is not None
    instance_id = preparation.prepared.instance.sandbox_instance_id
    handle = preparation.prepared.handle
    control_plane.release_prepared_sandbox(
        worker, run, worker_id="worker-a", prepared=preparation.prepared
    )
    assert provider.inspect(handle) is SandboxProviderState.UNKNOWN
    stored = repository._instances[(identity.platform_id, identity.tenant_id, instance_id)]
    assert stored.status is SandboxInstanceStatus.STOPPED


def test_expired_worker_lease_is_fenced_before_cleanup():
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = InMemorySandboxInstanceRepository()
    now = datetime(2026, 12, 13, tzinfo=UTC)
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_RUN,
        provider_kind=SandboxProviderKind.DOCKER,
    )
    leases = SandboxLeaseService(repository, clock=lambda: now)
    grant = leases.acquire(
        identity,
        policy,
        submitted_by_user_id=identity.user_id,
        conversation_id="conversation-a",
        run_id="run-a",
        worker_id="worker-old",
    )
    assert grant.instance is not None
    ready = leases.mark_provider_ready(
        identity, grant.instance, run_id="run-a", worker_id="worker-old",
        provider_ref="container:uncertain",
    )
    late = now + timedelta(seconds=policy.max_execution_seconds + 31)
    expired = repository.reclaim_expired_leases(late)
    assert len(expired) == 1
    assert expired[0].status is SandboxInstanceStatus.STOPPING
    assert expired[0].fencing_token == ready.fencing_token + 1
