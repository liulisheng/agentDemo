"""并发 PER_USER Run 复用同一 workspace lease 但保留逐 Run slot 隔离。"""

from pathlib import Path

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.sandbox_leases import SandboxLeaseService
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxProviderKind,
    SandboxReuseScope,
)
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.observability import RunRecord, RunSnapshot
from agent_platform.domain.sandbox import sha256_scope_key
from agent_platform.domain.workspaces import ConversationWorkspaceStatus
from agent_platform.infrastructure.artifact_repository import InMemoryArtifactRepository
from agent_platform.infrastructure.execution_slot_repository import (
    InMemorySandboxExecutionSlotRepository,
)
from agent_platform.infrastructure.sandbox_repository import InMemorySandboxInstanceRepository
from agent_platform.infrastructure.workspace_repository import (
    InMemoryConversationWorkspaceRepository,
)
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
)
from agent_platform.ports.storage import LocalObjectStore
from agent_platform.ports.workspaces import WorkspaceProfile


class _ConcurrentWorkspaceProvider:
    """内存 Provider 模拟同一宿主内独立 Run 子进程和共享 Workspace volume。"""

    provider_kind = SandboxProviderKind.DOCKER.value
    _CAPABILITIES = SandboxProviderCapabilities(
        provider_kind=provider_kind,
        runtime_classes=("runc",),
        persistent_workspace_mount=True,
        network_policy=True,
        resource_limits=True,
        supports_reuse=True,
        runtime_execution=True,
        concurrent_isolated_execution=True,
        persistent_runtime_session_home=True,
        concurrent_workspace_access=True,
        per_run_model_egress=True,
        max_concurrent_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
    )

    def __init__(self) -> None:
        self.hosts: dict[str, SandboxProviderState] = {}
        self.slots: dict[str, SandboxProviderState] = {}

    def availability(self, runtime_class="runc"):
        state = SandboxProviderState.AVAILABLE if runtime_class == "runc" else SandboxProviderState.UNAVAILABLE
        return SandboxProviderAvailability(state, "test provider", self._CAPABILITIES)

    def create(self, spec):
        handle = SandboxHandle(self.provider_kind, "host-" + spec.sandbox_instance_id, spec.sandbox_instance_id)
        self.hosts[handle.opaque_ref] = SandboxProviderState.PROVISIONING
        return handle

    def start(self, handle):
        self.hosts[handle.opaque_ref] = SandboxProviderState.RUNNING

    def inspect(self, handle):
        return self.hosts.get(handle.opaque_ref, SandboxProviderState.UNKNOWN)

    def sync_workspace_in(self, _handle, spec):
        return len(spec.authorized_workspaces)

    def sync_workspace_out(self, _handle, _spec):
        return 0

    def start_execution_slot(self, handle, spec, *, fencing_token):
        slot = SandboxExecutionSlot(handle.sandbox_instance_id, spec.run_id, "slot-" + spec.run_id, fencing_token)
        self.slots[slot.opaque_ref] = SandboxProviderState.RUNNING
        return slot

    def inspect_execution_slot(self, slot):
        return self.slots.get(slot.opaque_ref, SandboxProviderState.UNKNOWN)

    def stop_execution_slot(self, slot, *, timeout_seconds=10):
        self.slots[slot.opaque_ref] = SandboxProviderState.STOPPED

    def destroy_execution_slot(self, slot):
        self.slots.pop(slot.opaque_ref, None)

    def stop(self, handle, *, timeout_seconds=10):
        self.hosts[handle.opaque_ref] = SandboxProviderState.STOPPED

    def destroy(self, handle):
        self.hosts.pop(handle.opaque_ref, None)


class _RunLookup:
    def __init__(self, runs):
        self.runs = {run.run_id: run for run in runs}

    def get_run(self, _identity, run_id):
        return self.runs[run_id]


def test_sibling_per_user_runs_share_workspace_lease_and_last_slot_releases_it(tmp_path: Path) -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    conversations = ConversationService()
    workspace_profile = WorkspaceProfile(
        "shared-files", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit"),
        allowed_extensions=(".md", ".txt"),
    )
    workspace_repository = InMemoryConversationWorkspaceRepository()
    workspace_storage = LocalWorkspaceProvider(tmp_path / "workspace-data")
    workspace_service = ConversationWorkspaceService(
        workspace_repository, conversations,
        lambda _identity, _profile_id, version: workspace_profile if version == 1 else None,
        storage_provider=workspace_storage,
    )
    workspace_pairs = []
    for title in ("对话 A", "对话 B"):
        conversation = conversations.create_conversation(identity, title, is_group=False)
        workspace = workspace_service.ensure_workspace(
            identity, conversation.conversation_id, workspace_profile_id=workspace_profile.profile_id,
            workspace_profile_version=1,
        )
        workspace_pairs.append((conversation, workspace))

    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER,
        reuse_scope=SandboxReuseScope.PER_USER,
        runtime_class="runc",
        idle_ttl_seconds=60,
    )
    runs = [
        RunRecord(
            run_id=f"run-{index}", session_id=f"session-{index}",
            platform_id=identity.platform_id, tenant_id=identity.tenant_id,
            trace_id=f"trace-{index}", prompt_digest=sha256_scope_key(f"prompt-{index}"),
            snapshot=RunSnapshot(
                employee_id="employee-a", employee_version=1, skill_version_ids=(),
                tool_version_ids=(), execution_profile_id="profile-a",
                conversation_id=conversation.conversation_id, workspace_id=workspace.workspace_id,
                workspace_profile_id=workspace_profile.profile_id, workspace_profile_version=1,
                workspace_operations=("read", "create", "edit"),
                workspace_allowed_extensions=(".md", ".txt"),
                execution_isolation_policy=policy,
            ),
            status=RuntimeStatus.RUNNING, submitted_by_user_id=identity.user_id,
        )
        for index, (conversation, workspace) in enumerate(workspace_pairs)
    ]
    persistence = _RunLookup(runs)
    sandbox_repository = InMemorySandboxInstanceRepository()
    sandbox_repository.set_concurrency_preference(identity, 2)
    slot_repository = InMemorySandboxExecutionSlotRepository(sandbox_repository)
    workspace_service.configure_execution_slot_repository(slot_repository)
    provider = _ConcurrentWorkspaceProvider()
    control_plane = ControlPlaneService(
        catalog, FakeRuntimeAdapter(), persistence=persistence,
        workspace_service=workspace_service,
        sandbox_lease_service=SandboxLeaseService(
            sandbox_repository, slot_repository=slot_repository,
        ),
        sandbox_provider_registry=SandboxProviderRegistry([provider]),
    )
    owner = IdentityContext(
        identity.platform_id, identity.tenant_id, identity.user_id, frozenset(), auth_source="worker-owner",
    )
    workspace_token = 0
    prepared_runs = []
    for run in runs:
        worker = IdentityContext(
            identity.platform_id, identity.tenant_id, f"worker-{run.run_id}", frozenset(), auth_source="worker",
        )
        prepared = control_plane.prepare_claimed_sandbox(worker, run, worker_id=worker.user_id)
        assert prepared.prepared is not None
        assert prepared.prepared.slot_lease is not None
        assert prepared.prepared.execution_slot is not None
        prepared_runs.append((worker, run, prepared.prepared))
        if workspace_token == 0:
            workspace_token = prepared.prepared.workspace_leases[0].lease_fencing_token
        else:
            assert all(lease.lease_fencing_token == workspace_token for lease in prepared.prepared.workspace_leases)
            assert all(lease.lease_run_id == runs[0].run_id for lease in prepared.prepared.workspace_leases)

    assert prepared_runs[0][2].instance.sandbox_instance_id == prepared_runs[1][2].instance.sandbox_instance_id
    assert prepared_runs[0][2].execution_slot.opaque_ref != prepared_runs[1][2].execution_slot.opaque_ref
    shared_workspace_id = workspace_pairs[0][1].workspace_id
    assert shared_workspace_id in prepared_runs[0][2].slot_lease.authorized_workspace_ids
    assert slot_repository.shared_workspace_lease_allows(
        identity, workspace_id=shared_workspace_id,
        owner_run_id=runs[0].run_id, owner_worker_id=prepared_runs[0][0].user_id,
        sibling_run_id=runs[1].run_id, sibling_worker_id=prepared_runs[1][0].user_id,
    )
    base_manifest_revision = workspace_repository.get_workspace(
        owner, shared_workspace_id,
    ).manifest_revision
    for index, (worker, run, _prepared) in enumerate(prepared_runs):
        workspace_service.record_file(
            worker,
            shared_workspace_id,
            relative_path=f"sibling-{index}.txt",
            content=f"Run {index}".encode(),
            run_id=run.run_id,
            worker_id=worker.user_id,
            fencing_token=workspace_token,
            expected_revision=base_manifest_revision,
        )
    assert {item.relative_path for item in workspace_service.list_files(
        owner, workspace_pairs[0][0].conversation_id,
    )} == {"sibling-0.txt", "sibling-1.txt"}

    shared_workspace = workspace_pairs[0][1]
    shared_root = workspace_storage.root_for(shared_workspace)
    (shared_root / "collector-output.md").write_text("shared slot output", encoding="utf-8")
    collector = WorkspaceArtifactCollector(
        workspace_service,
        ArtifactService(InMemoryArtifactRepository(), LocalObjectStore(tmp_path / "objects")),
        workspace_storage,
        lambda _identity, _profile_id, *, version: workspace_profile if version == 1 else None,
    )
    sibling_collection = collector.collect(
        owner,
        workspace_id=shared_workspace.workspace_id,
        conversation_id=shared_workspace.conversation_id,
        workspace_profile_id=workspace_profile.profile_id,
        workspace_profile_version=1,
        run_id=runs[1].run_id,
        worker_id=prepared_runs[1][0].user_id,
        fencing_token=workspace_token,
        source_engine="fake",
        publish_artifacts=False,
    )
    assert not sibling_collection.failures
    assert sibling_collection.artifacts == ()
    assert [item.relative_path for item in workspace_service.list_files(
        owner, shared_workspace.conversation_id,
    )] == ["collector-output.md", "sibling-0.txt", "sibling-1.txt"]

    for worker, run, prepared in prepared_runs:
        control_plane.release_prepared_sandbox(worker, run, worker_id=worker.user_id, prepared=prepared)
    assert all(
        workspace_repository.get_workspace(owner, workspace.workspace_id).status is ConversationWorkspaceStatus.READY
        for _conversation, workspace in workspace_pairs
    )
