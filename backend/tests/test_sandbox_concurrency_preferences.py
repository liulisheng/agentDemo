"""个人沙箱并发偏好必须按认证身份隔离且在 Provider 未验收时保持串行。"""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.api.app import create_app
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.sandbox_leases import SandboxLeaseService
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.observability import RunRecord, RunSnapshot
from agent_platform.domain.sandbox import sha256_scope_key
from agent_platform.infrastructure.execution_slot_repository import (
    InMemorySandboxExecutionSlotRepository,
)
from agent_platform.infrastructure.sandbox_repository import InMemorySandboxInstanceRepository
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
)


def test_personal_concurrency_preferences_are_identity_scoped_and_default_to_one() -> None:
    repository = InMemorySandboxInstanceRepository()
    first = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    second = IdentityContext("platform-a", "tenant-a", "user-b", frozenset())

    assert repository.get_concurrency_preference(first) == 1
    repository.set_concurrency_preference(first, 3)
    assert repository.get_concurrency_preference(first) == 3
    assert repository.get_concurrency_preference(second) == 1


def test_personal_concurrency_preference_rejects_values_outside_supported_range() -> None:
    repository = InMemorySandboxInstanceRepository()
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())

    try:
        repository.set_concurrency_preference(identity, 11)
    except DomainError as error:
        assert error.code == "INVALID_ARGUMENT"
    else:
        raise AssertionError("out-of-range concurrency preference was accepted")


def test_api_keeps_provider_unaccepted_and_exposes_default_serial_limit() -> None:
    client = TestClient(create_app())
    headers = {"X-Fake-User": "admin-local"}

    response = client.get("/api/v1/runs/sandbox-concurrency", headers=headers)

    assert response.status_code == 200
    assert response.json() == {
        "max_concurrent_runs_per_user": 1,
        "effective_limit": 1,
        "provider_concurrency_enabled": False,
    }


def test_api_rejects_concurrency_until_provider_is_accepted() -> None:
    client = TestClient(create_app())
    response = client.put(
        "/api/v1/runs/sandbox-concurrency",
        headers={"X-Fake-User": "admin-local"},
        json={"max_concurrent_runs_per_user": 2},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "SANDBOX_CONCURRENCY_UNAVAILABLE"


def test_sandbox_usage_api_returns_only_the_authenticated_users_slot_count() -> None:
    repository = InMemorySandboxInstanceRepository()
    app = create_app(sandbox_instance_repository=repository)
    client = TestClient(app)
    identities = {
        "admin-local": FakeIdentityProvider().resolve_identity("admin-local"),
        "member-local": FakeIdentityProvider().resolve_identity("member-local"),
        "admin-other": FakeIdentityProvider().resolve_identity("admin-other"),
    }
    now = datetime.now(UTC)
    slot_repository = app.state.sandbox_execution_slot_repository

    def create_running_host(identity: IdentityContext, run_id: str, worker_id: str) -> str:
        owner_hash = sha256_scope_key(identity.tenant_id, identity.user_id)
        scope_hash = sha256_scope_key(identity.tenant_id, "user", identity.user_id)
        host = repository.reserve(
            identity, owner_user_hash=owner_hash, scope_type=SandboxReuseScope.PER_USER,
            scope_key_hash=scope_hash, policy_fingerprint=sha256_scope_key("api-slot-policy"),
            policy_version=1, provider_kind="DOCKER", runtime_class="runc",
            run_id=run_id, worker_id=worker_id,
            lease_expires_at=now + timedelta(minutes=5), idle_ttl_seconds=60,
            max_active_sandboxes_per_user=1, max_active_sandboxes_per_tenant=5, now=now,
        )
        assert host is not None
        host = repository.mark_running(
            identity, host.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=host.fencing_token, provider_ref="opaque-host", now=now,
        )
        repository.activate_shared_host(
            identity, host.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=host.fencing_token, now=now,
        )
        return host.sandbox_instance_id

    for user_id, slot_count in (("admin-local", 2), ("member-local", 1), ("admin-other", 1)):
        identity = identities[user_id]
        host_id = create_running_host(identity, generate_database_id(), f"{user_id}-host")
        for index in range(slot_count):
            lease = slot_repository.claim(
                identity, sandbox_instance_id=host_id, run_id=generate_database_id(),
                session_id=generate_database_id(), worker_id=f"{user_id}-worker-{index}",
                max_slots=2, lease_expires_at=now + timedelta(minutes=1),
            )
            assert lease is not None

    for user_id, expected_slots in (("admin-local", 2), ("member-local", 1), ("admin-other", 1)):
        response = client.get("/api/v1/runs/sandbox-usage", headers={"X-Fake-User": user_id})
        assert response.status_code == 200
        assert response.json()["user_active_slots"] == expected_slots


def test_idle_sandbox_usage_and_stop_are_owner_scoped_and_hide_provider_references() -> None:
    class ReclaimProvider:
        provider_kind = "DOCKER"

        def __init__(self) -> None:
            self.states: dict[str, SandboxProviderState] = {}
            self.destroyed: list[str] = []
            self.fail_stop = False

        def availability(self, runtime_class="default"):
            return SandboxProviderAvailability(
                SandboxProviderState.AVAILABLE,
                "test provider",
                SandboxProviderCapabilities(
                    provider_kind="DOCKER", runtime_classes=(runtime_class,),
                    persistent_workspace_mount=True, network_policy=True,
                    resource_limits=True, supports_reuse=True, runtime_execution=True,
                ),
            )

        def inspect(self, handle):
            return self.states.get(handle.sandbox_instance_id, SandboxProviderState.UNKNOWN)

        def stop(self, handle, *, timeout_seconds=10):
            del timeout_seconds
            if self.fail_stop:
                raise RuntimeError("provider stop unavailable")
            self.states[handle.sandbox_instance_id] = SandboxProviderState.STOPPED

        def destroy(self, handle):
            self.destroyed.append(handle.sandbox_instance_id)

    repository = InMemorySandboxInstanceRepository()
    provider = ReclaimProvider()
    client = TestClient(create_app(
        sandbox_instance_repository=repository,
        sandbox_provider_registry=SandboxProviderRegistry([provider]),
    ))
    identities = {
        user_id: FakeIdentityProvider().resolve_identity(user_id)
        for user_id in ("admin-local", "member-local", "admin-other")
    }
    now = datetime.now(UTC)
    sandbox_ids: dict[str, str] = {}
    for user_id, identity in identities.items():
        run_id = generate_database_id()
        worker_id = f"worker-{user_id}"
        owner_hash = sha256_scope_key(identity.tenant_id, identity.user_id)
        instance = repository.reserve(
            identity,
            owner_user_hash=owner_hash,
            scope_type=SandboxReuseScope.PER_CONVERSATION,
            scope_key_hash=sha256_scope_key(identity.tenant_id, "conversation", user_id),
            policy_fingerprint=sha256_scope_key("idle-visibility-policy"),
            policy_version=1,
            provider_kind="DOCKER",
            runtime_class="default",
            run_id=run_id,
            worker_id=worker_id,
            lease_expires_at=now + timedelta(minutes=5),
            idle_ttl_seconds=600,
            max_active_sandboxes_per_user=1,
            max_active_sandboxes_per_tenant=5,
            now=now,
        )
        assert instance is not None
        instance = repository.mark_running(
            identity, instance.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=instance.fencing_token, provider_ref=f"opaque-{user_id}", now=now,
        )
        repository.release(
            identity, instance.sandbox_instance_id, run_id=run_id, worker_id=worker_id,
            fencing_token=instance.fencing_token, idle_expires_at=now + timedelta(minutes=10), now=now,
        )
        provider.states[instance.sandbox_instance_id] = SandboxProviderState.RUNNING
        sandbox_ids[user_id] = instance.sandbox_instance_id

    own_usage = client.get("/api/v1/runs/sandbox-usage", headers={"X-Fake-User": "admin-local"})
    assert own_usage.status_code == 200
    assert own_usage.json()["used"] == 1
    assert [item["id"] for item in own_usage.json()["idle"]] == [sandbox_ids["admin-local"]]
    assert "provider_ref" not in own_usage.text and "scope_key_hash" not in own_usage.text

    other_usage = client.get("/api/v1/runs/sandbox-usage", headers={"X-Fake-User": "member-local"})
    assert [item["id"] for item in other_usage.json()["idle"]] == [sandbox_ids["member-local"]]
    denied = client.post(
        f"/api/v1/runs/sandboxes/{sandbox_ids['admin-local']}/stop",
        headers={"X-Fake-User": "member-local"},
    )
    assert denied.status_code == 404

    provider.fail_stop = True
    failed_stop = client.post(
        f"/api/v1/runs/sandboxes/{sandbox_ids['member-local']}/stop",
        headers={"X-Fake-User": "member-local"},
    )
    assert failed_stop.status_code == 400
    assert failed_stop.json()["code"] == "SANDBOX_RECLAIM_FAILED"
    preserved = repository.get_instance(
        identities["member-local"], sandbox_ids["member-local"]
    )
    assert preserved is not None and preserved.status.value == "STOPPING"
    assert repository.personal_usage(
        identities["member-local"], run_ids=(), now=now
    )[0] == 1
    provider.fail_stop = False

    stopped = client.post(
        f"/api/v1/runs/sandboxes/{sandbox_ids['admin-local']}/stop",
        headers={"X-Fake-User": "admin-local"},
    )
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "STOPPED"
    assert provider.destroyed == [sandbox_ids["admin-local"]]


def test_execution_slots_are_fenced_and_cannot_exceed_user_limit_across_hosts() -> None:
    repository = InMemorySandboxExecutionSlotRepository()
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    expires = datetime.now(UTC) + timedelta(minutes=1)
    first = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=1, lease_expires_at=expires,
    )

    assert first is not None and first.fencing_token == 1
    # Worker 身份不同，但额度归 Run 提交者，必须仍与其余宿主共享同一用户 cap。
    worker_identity = IdentityContext("platform-a", "tenant-a", "worker-b", frozenset())
    assert repository.claim(
        worker_identity, sandbox_instance_id="sandbox-b", run_id="run-b", session_id="session-b",
        worker_id="worker-b", owner_user_id=identity.user_id,
        max_slots=1, lease_expires_at=expires,
    ) is None
    assert repository.bind_provider_slot(
        identity, first, worker_id="worker-a", fencing_token=1, provider_slot_ref=b"opaque-slot",
    )
    assert not repository.release(identity, first, worker_id="worker-a", fencing_token=0)
    assert repository.release(identity, first, worker_id="worker-a", fencing_token=1)

    # 一个租户中的其他用户有独立额度，不受前一用户的活动槽位影响。
    other = IdentityContext("platform-a", "tenant-a", "user-b", frozenset())
    assert repository.claim(
        other, sandbox_instance_id="sandbox-b", run_id="run-c", session_id="session-c",
        worker_id="worker-c", max_slots=1, lease_expires_at=expires,
    ) is not None


def test_effective_limit_one_queues_second_run_before_provider_starts_its_slot() -> None:
    class ConcurrentProvider:
        provider_kind = "DOCKER"
        capabilities = SandboxProviderCapabilities(
            provider_kind="DOCKER", runtime_classes=("runc",),
            persistent_workspace_mount=True, network_policy=True, resource_limits=True,
            supports_reuse=True, runtime_execution=True, persistent_runtime_session_home=True,
            concurrent_isolated_execution=True, max_concurrent_slots=2,
            concurrent_workspace_access=True, per_run_model_egress=True,
            concurrent_total_cpu_millis=2000, concurrent_total_memory_mb=1024,
            concurrent_total_pids=256,
        )

        def __init__(self):
            self.host_state = SandboxProviderState.STOPPED
            self.started_slots: list[str] = []
            self.slot_states: dict[str, SandboxProviderState] = {}

        def availability(self, _runtime_class="runc"):
            return SandboxProviderAvailability(SandboxProviderState.AVAILABLE, "test", self.capabilities)

        def create(self, spec):
            self.host = SandboxHandle("DOCKER", "a" * 64, spec.sandbox_instance_id)
            return self.host

        def start(self, _handle):
            self.host_state = SandboxProviderState.RUNNING

        def inspect(self, _handle):
            return self.host_state

        def start_execution_slot(self, handle, spec, *, fencing_token):
            self.started_slots.append(spec.run_id)
            reference = "slot-" + spec.run_id
            self.slot_states[reference] = SandboxProviderState.RUNNING
            return SandboxExecutionSlot(handle.sandbox_instance_id, spec.run_id, reference, fencing_token)

        def inspect_execution_slot(self, slot):
            return self.slot_states.get(slot.opaque_ref, SandboxProviderState.STOPPED)

        def stop_execution_slot(self, slot, *, timeout_seconds=10):
            del timeout_seconds
            self.slot_states[slot.opaque_ref] = SandboxProviderState.STOPPED

        def destroy_execution_slot(self, slot):
            self.slot_states.pop(slot.opaque_ref, None)

        def stop(self, _handle, *, timeout_seconds=10):
            del timeout_seconds
            self.host_state = SandboxProviderState.STOPPED

        def destroy(self, _handle):
            return None

    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    provider = ConcurrentProvider()
    sandbox_repository = InMemorySandboxInstanceRepository()
    slot_repository = InMemorySandboxExecutionSlotRepository(sandbox_repository)
    lease_service = SandboxLeaseService(sandbox_repository, slot_repository=slot_repository)
    control_plane = ControlPlaneService(
        CatalogService(InMemoryCatalogRepository()), FakeRuntimeAdapter(),
        sandbox_lease_service=lease_service,
        sandbox_provider_registry=SandboxProviderRegistry([provider]),
    )
    policy = ExecutionIsolationPolicy(
        provider_kind="DOCKER", reuse_scope=SandboxReuseScope.PER_USER, runtime_class="runc",
        max_active_sandboxes_per_user=3,
    )

    def queued_run():
        return RunRecord(
            run_id=generate_database_id(), session_id=generate_database_id(),
            platform_id=identity.platform_id, tenant_id=identity.tenant_id,
            trace_id=generate_database_id(), prompt_digest="a" * 64,
            snapshot=RunSnapshot(
                employee_id="employee-a", employee_version=1, skill_version_ids=(),
                tool_version_ids=(), execution_profile_id="profile-a",
                execution_isolation_policy=policy,
            ),
            status=RuntimeStatus.QUEUED, submitted_by_user_id=identity.user_id,
        )

    first_run = queued_run()
    first = control_plane.prepare_claimed_sandbox(identity, first_run, worker_id="worker-1")
    assert first.prepared is not None
    assert provider.started_slots == [first_run.run_id]

    second = control_plane.prepare_claimed_sandbox(identity, queued_run(), worker_id="worker-2")

    assert second.prepared is None
    assert second.queue_reason == "SANDBOX_SLOT_LIMIT_REACHED"
    assert provider.started_slots == [first_run.run_id]
    control_plane.release_prepared_sandbox(
        identity, first_run, worker_id="worker-1", prepared=first.prepared, force_destroy=True,
    )

    # 再次领取已有 IDLE 宿主会先带当前 Run lease；启动 slot 前必须原子切回共享宿主模式。
    now = datetime.now(UTC)
    bootstrap_run_id = generate_database_id()
    bootstrap_worker = "idle-host-bootstrap"
    idle_host = sandbox_repository.reserve(
        identity, owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "user", identity.user_id),
        policy_fingerprint=SandboxLeaseService._policy_fingerprint(policy), policy_version=policy.version,
        provider_kind="DOCKER", runtime_class="runc", run_id=bootstrap_run_id,
        worker_id=bootstrap_worker, lease_expires_at=now + timedelta(minutes=1),
        idle_ttl_seconds=60, max_active_sandboxes_per_user=3,
        max_active_sandboxes_per_tenant=5, now=now,
    )
    assert idle_host is not None
    idle_host = sandbox_repository.mark_running(
        identity, idle_host.sandbox_instance_id, run_id=bootstrap_run_id,
        worker_id=bootstrap_worker, fencing_token=idle_host.fencing_token,
        provider_ref="a" * 64, now=now,
    )
    idle_host = sandbox_repository.release(
        identity, idle_host.sandbox_instance_id, run_id=bootstrap_run_id,
        worker_id=bootstrap_worker, fencing_token=idle_host.fencing_token,
        idle_expires_at=now + timedelta(minutes=1), now=now,
    )
    provider.host = SandboxHandle("DOCKER", "a" * 64, idle_host.sandbox_instance_id)
    provider.host_state = SandboxProviderState.RUNNING

    idle_run = queued_run()
    reused_idle = control_plane.prepare_claimed_sandbox(identity, idle_run, worker_id="worker-idle")

    assert reused_idle.prepared is not None
    shared_host = sandbox_repository.get_instance(identity, idle_host.sandbox_instance_id)
    assert shared_host is not None and shared_host.current_run_id is None
    assert provider.started_slots[-1] == idle_run.run_id
    control_plane.release_prepared_sandbox(
        identity, idle_run, worker_id="worker-idle", prepared=reused_idle.prepared, force_destroy=True,
    )


def test_empty_slot_check_keeps_host_owned_by_a_legacy_run_lease() -> None:
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    now = datetime.now(UTC)
    host_repository = InMemorySandboxInstanceRepository()
    slot_repository = InMemorySandboxExecutionSlotRepository(host_repository)
    host = host_repository.reserve(
        identity, owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "user", identity.user_id),
        policy_fingerprint=sha256_scope_key("legacy-policy"), policy_version=1,
        provider_kind="DOCKER", runtime_class="runc", run_id=generate_database_id(),
        worker_id="legacy-worker", lease_expires_at=now + timedelta(minutes=1),
        idle_ttl_seconds=60, max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5, now=now,
    )
    assert host is not None
    host = host_repository.mark_running(
        identity, host.sandbox_instance_id, run_id=host.current_run_id or "",
        worker_id=host.current_worker_id or "", fencing_token=host.fencing_token,
        provider_ref="legacy-host", now=now,
    )

    state, provider_ref = slot_repository.idle_host_if_empty(
        identity, host.sandbox_instance_id, idle_expires_at=None,
    )

    current = host_repository.get_instance(identity, host.sandbox_instance_id)
    assert (state, provider_ref) == ("RUNNING", "legacy-host")
    assert current is not None and current.current_run_id == host.current_run_id


def test_sandbox_lease_service_calls_slot_fence_with_keyword_only_time() -> None:
    now = datetime.now(UTC)

    class KeywordOnlySlotRepository:
        received = None

        def fence_expired(self, *, now, worker_id, limit, platform_id):
            self.received = (now, worker_id, limit, platform_id)
            return ()

    slots = KeywordOnlySlotRepository()
    service = SandboxLeaseService(
        InMemorySandboxInstanceRepository(), slot_repository=slots, clock=lambda: now,
    )

    assert service.fence_expired_execution_slots(
        worker_id="sandbox-reclaimer", limit=23, platform_id="platform-a",
    ) == ()
    assert slots.received == (now, "sandbox-reclaimer", 23, "platform-a")


def test_distinct_conversations_can_claim_distinct_slots_but_session_cannot() -> None:
    repository = InMemorySandboxExecutionSlotRepository()
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    expires = datetime.now(UTC) + timedelta(minutes=1)
    first = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=2, lease_expires_at=expires,
    )
    second = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-b", session_id="session-b",
        worker_id="worker-b", max_slots=2, lease_expires_at=expires,
    )

    assert first is not None and second is not None
    assert first.slot_id != second.slot_id
    assert first.sandbox_instance_id == second.sandbox_instance_id == "sandbox-a"
    assert repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-c", session_id="session-a",
        worker_id="worker-c", max_slots=2, lease_expires_at=expires,
    ) is None


def test_per_user_host_stays_running_until_last_slot_releases() -> None:
    host_repository = InMemorySandboxInstanceRepository()
    slot_repository = InMemorySandboxExecutionSlotRepository(host_repository)
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    now = datetime.now(UTC)
    scope_hash = sha256_scope_key(identity.tenant_id, "user", identity.user_id)
    host = host_repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=scope_hash,
        policy_fingerprint=sha256_scope_key("policy"),
        policy_version=1,
        provider_kind="provider",
        runtime_class="default",
        run_id="bootstrap-run",
        worker_id="bootstrap-worker",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert host is not None
    host = host_repository.mark_running(
        identity, host.sandbox_instance_id, run_id="bootstrap-run", worker_id="bootstrap-worker",
        fencing_token=host.fencing_token, provider_ref="opaque-host", now=now,
    )
    host = host_repository.activate_shared_host(
        identity, host.sandbox_instance_id, run_id="bootstrap-run", worker_id="bootstrap-worker",
        fencing_token=host.fencing_token, now=now,
    )
    reused = host_repository.reserve(
        identity,
        owner_user_hash=host.owner_user_hash,
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=scope_hash,
        policy_fingerprint=host.policy_fingerprint,
        policy_version=1,
        provider_kind="provider",
        runtime_class="default",
        run_id="run-b",
        worker_id="worker-b",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
        share_running=True,
    )
    assert reused is not None and reused.sandbox_instance_id == host.sandbox_instance_id
    first = slot_repository.claim(
        identity, sandbox_instance_id=host.sandbox_instance_id, run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=2, lease_expires_at=now + timedelta(minutes=1),
    )
    second = slot_repository.claim(
        identity, sandbox_instance_id=host.sandbox_instance_id, run_id="run-b", session_id="session-b",
        worker_id="worker-b", max_slots=2, lease_expires_at=now + timedelta(minutes=1),
    )
    assert first is not None and second is not None
    owner_hash = sha256_scope_key(identity.tenant_id, identity.user_id)
    assert slot_repository.personal_active_count(identity, owner_user_hash=owner_hash) == 2
    other_user = IdentityContext("platform-a", "tenant-a", "user-b", frozenset())
    assert slot_repository.personal_active_count(
        other_user, owner_user_hash=sha256_scope_key(other_user.tenant_id, other_user.user_id),
    ) == 0
    for slot, worker in ((first, "worker-a"), (second, "worker-b")):
        assert slot_repository.bind_provider_slot(
            identity, slot, worker_id=worker, fencing_token=slot.fencing_token,
            provider_slot_ref=(worker + "-opaque").encode(),
        )
    status, _ = slot_repository.release_shared_slot(
        identity, first, worker_id="worker-a", fencing_token=first.fencing_token, idle_expires_at=now + timedelta(minutes=1),
    )
    assert status == "RUNNING"
    status, _ = slot_repository.release_shared_slot(
        identity, second, worker_id="worker-b", fencing_token=second.fencing_token, idle_expires_at=now + timedelta(minutes=1),
    )
    assert status == "IDLE"
    assert host_repository.get_instance(identity, host.sandbox_instance_id).status.value == "IDLE"


def test_provider_concurrency_capability_is_opt_in_and_has_a_consistent_limit() -> None:
    legacy = SandboxProviderCapabilities(
        provider_kind="legacy", runtime_classes=("default",), persistent_workspace_mount=False,
        network_policy=False, resource_limits=False, supports_reuse=True,
    )
    assert legacy.concurrent_isolated_execution is False
    assert legacy.max_concurrent_slots == 1

    verified = SandboxProviderCapabilities(
        provider_kind="isolated", runtime_classes=("default",), persistent_workspace_mount=True,
        network_policy=True, resource_limits=True, supports_reuse=True, runtime_execution=True,
        concurrent_isolated_execution=True, persistent_runtime_session_home=True, max_concurrent_slots=4,
        concurrent_workspace_access=True, per_run_model_egress=True,
        concurrent_total_cpu_millis=4000, concurrent_total_memory_mb=2048,
        concurrent_total_pids=512, concurrent_pids_per_slot=128,
    )
    assert verified.max_concurrent_slots == 4
    policy = ExecutionIsolationPolicy(cpu_limit_millis=1500, memory_limit_mb=768)
    assert verified.safe_slot_limit(policy) == 2

    try:
        SandboxProviderCapabilities(
            provider_kind="legacy", runtime_classes=("default",), persistent_workspace_mount=False,
            network_policy=False, resource_limits=False, supports_reuse=True, max_concurrent_slots=2,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("non-isolated provider accepted a multi-slot limit")

    try:
        SandboxProviderCapabilities(
            provider_kind="incomplete", runtime_classes=("default",), persistent_workspace_mount=False,
            network_policy=False, resource_limits=False, supports_reuse=True,
            concurrent_isolated_execution=True, max_concurrent_slots=2,
            concurrent_workspace_access=True, per_run_model_egress=True,
        )
    except ValueError:
        pass
    else:
        raise AssertionError("provider without runtime/resource attestation claimed isolated execution")


def test_expired_execution_slot_fences_late_worker_and_preserves_unknown_cleanup() -> None:
    repository = InMemorySandboxExecutionSlotRepository()
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    expires = datetime.now(UTC) - timedelta(seconds=1)
    lease = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=1, lease_expires_at=expires,
    )
    assert lease is not None

    fenced = repository.fence_expired(datetime.now(UTC), worker_id="slot-reclaimer")

    assert len(fenced) == 1
    assert fenced[0].fencing_token == lease.fencing_token + 1
    assert fenced[0].worker_id == "slot-reclaimer"
    assert not repository.release(identity, lease, worker_id="worker-a", fencing_token=lease.fencing_token)
    assert not repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-b", session_id="session-b",
        worker_id="worker-b", max_slots=1, lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    assert repository.release(
        identity, fenced[0], worker_id="slot-reclaimer", fencing_token=fenced[0].fencing_token,
    )
    next_lease = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-b", session_id="session-b",
        worker_id="worker-b", max_slots=1, lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    assert next_lease is not None
    assert repository.mark_unknown(
        identity, next_lease, worker_id="worker-b", fencing_token=next_lease.fencing_token,
    )
    recovered_unknown = repository.fence_expired(
        datetime.now(UTC), worker_id="replacement-reclaimer",
    )
    assert len(recovered_unknown) == 1
    assert recovered_unknown[0].state.value == "STOPPING"
    assert recovered_unknown[0].worker_id == "replacement-reclaimer"
    assert recovered_unknown[0].fencing_token == next_lease.fencing_token + 1


def test_unknown_slot_can_be_released_after_its_host_was_already_stopped() -> None:
    from types import SimpleNamespace

    host = SimpleNamespace(
        status=SimpleNamespace(value="RUNNING"), provider_ref="opaque-host",
    )

    class HostRepository:
        def get_instance(self, _identity, _sandbox_instance_id):
            return host

        def mark_shared_host_active(self, _identity, _sandbox_instance_id):
            return None

    repository = InMemorySandboxExecutionSlotRepository(HostRepository())
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    lease = repository.claim(
        identity, sandbox_instance_id="sandbox-a", run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=1, lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    assert lease is not None
    assert repository.mark_unknown(
        identity, lease, worker_id="worker-a", fencing_token=lease.fencing_token,
    )
    host.status.value = "STOPPED"

    state, provider_ref = repository.release_shared_slot(
        identity, lease, worker_id="worker-a", fencing_token=lease.fencing_token,
        idle_expires_at=None,
    )

    assert (state, provider_ref) == ("STOPPED", None)
