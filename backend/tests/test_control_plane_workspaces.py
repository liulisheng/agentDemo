from dataclasses import replace
from pathlib import Path

import pytest

from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.adapters.sandbox.fake import FakeSandboxProvider
from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversation_turns import ConversationTurnService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.sandbox_leases import SandboxLeaseService
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
from agent_platform.domain.catalog import SkillType
from agent_platform.domain.common import DomainError
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxProviderKind,
    SandboxReuseScope,
)
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.observability import RunRecord, RunSnapshot
from agent_platform.infrastructure.artifact_repository import InMemoryArtifactRepository
from agent_platform.infrastructure.sandbox_repository import InMemorySandboxInstanceRepository
from agent_platform.infrastructure.workspace_repository import (
    InMemoryConversationWorkspaceRepository,
)
from agent_platform.ports.runtime import RuntimeEvent
from agent_platform.ports.sandbox_provider import SandboxProviderState
from agent_platform.ports.storage import LocalObjectStore
from agent_platform.ports.workspaces import WorkspaceProfile


class _ClaimedRunRepository:
    def __init__(self, run):
        self.run = run
        self.spans = []

    def get_run(self, _identity, run_id):
        assert run_id == self.run.run_id
        return self.run

    def is_run_lease_current(self, _identity, run_id, worker_id, fencing_token):
        return run_id == self.run.run_id and worker_id == self.run.worker_id and fencing_token == self.run.fencing_token

    def list_session_trace(self, _identity, _session_id):
        return tuple(self.spans)

    def save_session_runtime_refs(self, *_args, **_kwargs):
        return None

    def complete_run(self, _identity, run, fencing_token, spans, _usage):
        if fencing_token != self.run.fencing_token:
            return False
        self.run = run
        self.spans = list(spans)
        return True


class _CancelledWorkspaceRuntime(FakeRuntimeAdapter):
    """取消终态仍保留已完整写入工作区的文件，供 Collector 收集。"""

    def run(self, request):
        return replace(super().run(request), status=RuntimeStatus.CANCELLED, text="")


def test_single_agent_run_pins_and_creates_conversation_workspace(tmp_path: Path) -> None:
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset({"admin"}))
    catalog = CatalogService(InMemoryCatalogRepository())
    workspace_profile = WorkspaceProfile(
        "workspace-profile", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit"), allowed_extensions=(".txt", ".md"),
    )
    catalog.repository.save_workspace_profile(identity, workspace_profile, version=3)
    catalog.create_profile(
        identity, "fake", "fake-model", workspace_profile_id=workspace_profile.profile_id,
        workspace_profile_version=3,
    )
    skill = catalog.create_skill(identity, "文件工作", SkillType.INSTRUCTION, "只在工作区处理文件", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "文件助手", "整理文件", "整理本会话文件")
    version = catalog.create_employee_version(
        identity, employee.employee_id, "在授权工作区操作文件", [skill.skill_id], []
    )
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = catalog.deploy(identity, employee.employee_id, version.version)
    from tests._runtime_config_helpers import configure_in_memory_deployment
    deployment = configure_in_memory_deployment(catalog, identity, deployment)

    conversations = ConversationService()
    workspace_repository = InMemoryConversationWorkspaceRepository()
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    workspace_service = ConversationWorkspaceService(
        workspace_repository, conversations, catalog.repository.get_workspace_profile,
        storage_provider=provider,
    )
    artifact_repository = InMemoryArtifactRepository()
    artifact_service = ArtifactService(artifact_repository, LocalObjectStore(tmp_path / "objects"))
    collector = WorkspaceArtifactCollector(
        workspace_service, artifact_service, provider, catalog.repository.get_workspace_profile
    )
    control_plane = ControlPlaneService(
        catalog, _CancelledWorkspaceRuntime(), workspace_service=workspace_service,
        workspace_artifact_collector=collector,
    )
    session = control_plane.create_session(identity, deployment.deployment_id)
    conversation = conversations.create_conversation(identity, "新对话", is_group=False)
    conversations.bind_agent(
        identity, conversation.conversation_id, employee.employee_id, employee.name, session.session_id
    )
    submission = ConversationTurnService(conversations, control_plane).submit(
        identity, conversation.conversation_id, "创建说明文件", "idempotency-workspace-1",
        employee_id=employee.employee_id,
    )

    snapshot = submission.run.snapshot
    assert snapshot.conversation_id == conversation.conversation_id
    assert snapshot.workspace_profile_id == workspace_profile.profile_id
    assert snapshot.workspace_profile_version == 3
    assert snapshot.workspace_operations == ("read", "create", "edit")
    assert snapshot.workspace_id is not None
    workspace = workspace_repository.get_workspace(identity, snapshot.workspace_id)
    assert workspace.conversation_id == conversation.conversation_id
    assert workspace.storage_ref.startswith("workspace:")
    assert str(tmp_path) not in workspace.storage_ref
    (provider.root_for(workspace) / "result.txt").write_text("worker output", encoding="utf-8")
    submission.run.status = RuntimeStatus.RUNNING
    submission.run.worker_id = "worker-workspace-test"
    submission.run.fencing_token = 1
    persistence = _ClaimedRunRepository(submission.run)
    control_plane.persistence = persistence
    worker_identity = IdentityContext(
        identity.platform_id, identity.tenant_id, "worker-local", frozenset({"worker"}), auth_source="worker"
    )
    executed = control_plane.execute_claimed_run(
        worker_identity,
        submission.run,
        control_plane.get_session(identity, session.session_id),
        "创建说明文件",
        worker_id="worker-workspace-test",
        fencing_token=1,
    )
    assert executed.status is RuntimeStatus.CANCELLED, executed.error_category
    control_plane.persistence = None
    assert executed.runtime_reference is not None
    assert executed.runtime_reference.runtime_workspace_ref == snapshot.workspace_id
    from agent_platform.api.route_modules.serializers import _run_response
    serialized_snapshot = _run_response(executed)["snapshot"]
    assert serialized_snapshot["workspace_profile_id"] == workspace_profile.profile_id
    assert serialized_snapshot["workspace_profile_version"] == 3
    assert serialized_snapshot["workspace_file_operations"] == ["read", "create", "edit"]
    assert workspace_repository.get_workspace(identity, snapshot.workspace_id).status.value == "READY"
    artifacts = tuple(artifact_repository._artifacts.values())
    assert len(artifacts) == 1
    assert artifacts[0].filename == "result.txt"
    assert artifacts[0].status.value == "READY"
    assert artifact_service.read_bytes(identity, artifacts[0].artifact_id) == b"worker output"
    workspace_spans = [
        span for span in control_plane.get_session_trace(identity, session.session_id)
        if span.span_type.value == "workspace" and span.run_id == submission.run.run_id
    ]
    assert [span.status for span in workspace_spans] == ["ready", "mounted", "collected", "released"]
    # 配置更新只影响新 Session；旧会话仍使用 v3 的操作 allowlist。
    updated_profile = replace(workspace_profile, file_operations=("read", "create", "edit", "delete"))
    catalog.repository.save_workspace_profile(identity, updated_profile, version=4)
    current = catalog.repository.get_deployment_runtime_config(identity, deployment.deployment_id)
    catalog.repository.save_deployment_runtime_config(
        identity,
        deployment.deployment_id,
        current.config_version,
        replace(current, config_version=current.config_version + 1, workspace_profile_version=4),
    )
    new_session = control_plane.create_session(identity, deployment.deployment_id)
    new_conversation = conversations.create_conversation(identity, "新策略对话", is_group=False)
    conversations.bind_agent(
        identity, new_conversation.conversation_id, employee.employee_id, employee.name, new_session.session_id
    )
    new_submission = ConversationTurnService(conversations, control_plane).submit(
        identity, new_conversation.conversation_id, "删除这个草稿", "idempotency-workspace-2",
        employee_id=employee.employee_id,
    )
    old_again = ConversationTurnService(conversations, control_plane).submit(
        identity, conversation.conversation_id, "继续编辑说明", "idempotency-workspace-3",
        employee_id=employee.employee_id,
    )
    assert new_submission.run.snapshot.workspace_profile_version == 4
    assert "delete" in new_submission.run.snapshot.workspace_operations
    assert old_again.run.snapshot.workspace_profile_version == 3
    assert "delete" not in old_again.run.snapshot.workspace_operations




def test_workspace_tool_trace_keeps_content_and_host_path_out_of_attributes() -> None:
    event = RuntimeEvent(
        "tool/call",
        "TOOL",
        {"data": {"name": "workspace_create", "arguments": {"path": "report.txt", "content": "secret file body"}}},
    )
    attributes = ControlPlaneService._trace_event_attributes(event)
    rendered = str(attributes)
    assert "arguments_sha256" in rendered
    assert "secret file body" not in rendered
    assert "/var/lib/agent-platform" not in rendered


def test_participant_workspace_listing_excludes_other_users_and_deleted_conversations(tmp_path):
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    other_user = IdentityContext("platform-a", "tenant-a", "user-b", frozenset())
    conversations = ConversationService()
    repository = InMemoryConversationWorkspaceRepository()
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    profile = WorkspaceProfile(
        "shared-profile",
        mode="persistent",
        files=True,
        persistent=True,
        file_operations=("read", "create", "edit"),
        allowed_extensions=(".md", ".txt"),
    )
    service = ConversationWorkspaceService(
        repository,
        conversations,
        lambda _identity, _profile_id, version: profile,
        storage_provider=provider,
    )

    first = conversations.create_conversation(identity, "对话甲", is_group=False)
    second = conversations.create_conversation(identity, "对话乙", is_group=False)
    private = conversations.create_conversation(other_user, "用户乙私有", is_group=False)
    removed = conversations.create_conversation(identity, "已移除参与者的对话", is_group=True)
    removed_workspace = service.ensure_workspace(
        identity,
        removed.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    first_workspace = service.ensure_workspace(
        identity,
        first.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    second_workspace = service.ensure_workspace(
        identity,
        second.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    private_workspace = service.ensure_workspace(
        other_user,
        private.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    conversations._participants[(identity.platform_id, identity.tenant_id, removed.conversation_id)] = {
        "user-b"
    }

    accessible = service.list_authorized_participant_workspaces(identity)

    assert {item.workspace.workspace_id for item in accessible} == {
        first_workspace.workspace_id,
        second_workspace.workspace_id,
    }
    assert private_workspace.workspace_id not in {item.workspace.workspace_id for item in accessible}
    assert removed_workspace.workspace_id not in {item.workspace.workspace_id for item in accessible}
    assert {item.conversation_title for item in accessible} == {"对话甲", "对话乙"}


def test_conversation_workspace_writer_lease_conflict_is_reported_for_queueing(tmp_path):
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    conversations = ConversationService()
    conversation = conversations.create_conversation(identity, "串行工作区", is_group=False)
    profile = WorkspaceProfile(
        "serial-profile",
        mode="persistent",
        files=True,
        persistent=True,
        file_operations=("read", "create", "edit"),
        allowed_extensions=(".md",),
    )
    repository = InMemoryConversationWorkspaceRepository()
    service = ConversationWorkspaceService(
        repository,
        conversations,
        lambda _identity, _profile_id, *, version: profile,
        storage_provider=LocalWorkspaceProvider(tmp_path / "serial-workspaces"),
    )
    workspace = service.ensure_workspace(
        identity,
        conversation.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )

    service.acquire_worker_lease(
        identity,
        workspace.workspace_id,
        conversation_id=conversation.conversation_id,
        run_id="run-current",
        worker_id="worker-a",
        ttl_seconds=60,
    )
    with pytest.raises(DomainError) as contention:
        service.acquire_worker_lease(
            identity,
            workspace.workspace_id,
            conversation_id=conversation.conversation_id,
            run_id="run-next",
            worker_id="worker-b",
            ttl_seconds=60,
        )
    assert contention.value.code == "WORKSPACE_LEASE_HELD"


def test_per_user_claim_queues_on_other_conversation_lease_then_locks_all_workspaces(
    tmp_path,
):
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    worker = IdentityContext(
        identity.platform_id,
        identity.tenant_id,
        "worker-a",
        frozenset(),
        auth_source="worker",
    )
    conversations = ConversationService()
    first_conversation = conversations.create_conversation(identity, "对话甲", is_group=False)
    second_conversation = conversations.create_conversation(identity, "对话乙", is_group=False)
    profile = WorkspaceProfile(
        "per-user-profile",
        mode="persistent",
        files=True,
        persistent=True,
        file_operations=("read", "create", "edit"),
        allowed_extensions=(".md", ".txt"),
    )
    workspace_repository = InMemoryConversationWorkspaceRepository()
    workspace_provider = LocalWorkspaceProvider(tmp_path / "per-user-workspaces")
    workspace_service = ConversationWorkspaceService(
        workspace_repository,
        conversations,
        lambda _identity, _profile_id, *, version: profile,
        storage_provider=workspace_provider,
    )
    first_workspace = workspace_service.ensure_workspace(
        identity,
        first_conversation.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    second_workspace = workspace_service.ensure_workspace(
        identity,
        second_conversation.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    workspaces_by_id = sorted((first_workspace, second_workspace), key=lambda item: item.workspace_id)
    current_workspace = workspaces_by_id[0]
    blocked_workspace = workspaces_by_id[1]
    # 模拟另一 PER_CONVERSATION Run 正占用排序靠后的 Conversation Workspace。
    held_by_conversation_run = workspace_service.acquire_worker_lease(
        worker,
        blocked_workspace.workspace_id,
        conversation_id=blocked_workspace.conversation_id,
        run_id="run-per-conversation",
        worker_id="worker-conversation",
        ttl_seconds=300,
    )
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_USER,
        provider_kind=SandboxProviderKind.FAKE,
    )
    run = RunRecord(
        run_id="run-per-user",
        session_id="session-per-user",
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        trace_id="trace-per-user",
        prompt_digest="a" * 64,
        snapshot=RunSnapshot(
            employee_id="employee-a",
            employee_version=1,
            skill_version_ids=(),
            tool_version_ids=(),
            execution_profile_id="profile-a",
            conversation_id=current_workspace.conversation_id,
            workspace_id=current_workspace.workspace_id,
            workspace_profile_id=profile.profile_id,
            workspace_profile_version=1,
            workspace_operations=("read", "create", "edit"),
            workspace_allowed_extensions=(".md", ".txt"),
            execution_isolation_policy=policy,
        ),
        status=RuntimeStatus.QUEUED,
        submitted_by_user_id=identity.user_id,
    )
    class WorkspaceFakeSandboxProvider(FakeSandboxProvider):
        _CAPABILITIES = replace(
            FakeSandboxProvider._CAPABILITIES,
            persistent_workspace_mount=True,
        )

        def sync_workspace_in(self, _handle, spec):
            self.last_launch_spec = spec
            return len(spec.authorized_workspaces)

        def sync_workspace_out(self, _handle, _spec):
            return 0

    sandbox_provider = WorkspaceFakeSandboxProvider()
    sandbox_repository = InMemorySandboxInstanceRepository()
    control_plane = ControlPlaneService(
        CatalogService(InMemoryCatalogRepository()),
        FakeRuntimeAdapter(),
        workspace_service=workspace_service,
        sandbox_lease_service=SandboxLeaseService(sandbox_repository),
        sandbox_provider_registry=SandboxProviderRegistry([sandbox_provider]),
    )

    queued = control_plane.prepare_claimed_sandbox(worker, run, worker_id="worker-per-user")

    assert queued.prepared is None
    assert queued.queue_reason == "WORKSPACE_SCOPE_BUSY"
    assert not sandbox_repository._instances
    released_partial = workspace_repository.get_workspace(identity, current_workspace.workspace_id)
    assert released_partial.lease_run_id is None
    still_held = workspace_repository.get_workspace(identity, blocked_workspace.workspace_id)
    assert still_held.lease_run_id == held_by_conversation_run.lease_run_id

    workspace_service.release_worker_lease(
        worker,
        blocked_workspace.workspace_id,
        run_id=held_by_conversation_run.lease_run_id,
        worker_id=held_by_conversation_run.lease_worker_id,
        fencing_token=held_by_conversation_run.lease_fencing_token,
    )
    prepared = control_plane.prepare_claimed_sandbox(worker, run, worker_id="worker-per-user")
    assert prepared.prepared is not None
    assert {lease.workspace_id for lease in prepared.prepared.workspace_leases} == {
        first_workspace.workspace_id,
        second_workspace.workspace_id,
    }
    assert {access.conversation_id for access in prepared.prepared.authorized_workspaces} == {
        first_conversation.conversation_id,
        second_conversation.conversation_id,
    }
    assert {
        mount.workspace_id
        for mount in sandbox_provider.last_launch_spec.authorized_workspaces
    } == {first_workspace.workspace_id, second_workspace.workspace_id}
    control_plane.release_prepared_sandbox(
        worker,
        run,
        worker_id="worker-per-user",
        prepared=prepared.prepared,
        force_destroy=True,
    )
    assert sandbox_provider.availability("default").state is SandboxProviderState.AVAILABLE


def test_collecting_shared_conversation_output_updates_its_own_manifest_without_publishing(
    tmp_path,
):
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset())
    conversations = ConversationService()
    conversation = conversations.create_conversation(identity, "共享对话", is_group=False)
    profile = WorkspaceProfile(
        "shared-output-profile",
        mode="persistent",
        files=True,
        persistent=True,
        file_operations=("read", "create", "edit"),
        allowed_extensions=(".md", ".txt"),
    )
    repository = InMemoryConversationWorkspaceRepository()
    provider = LocalWorkspaceProvider(tmp_path / "shared-output-workspaces")
    workspaces = ConversationWorkspaceService(
        repository,
        conversations,
        lambda _identity, _profile_id, *, version: profile,
        storage_provider=provider,
    )
    workspace = workspaces.ensure_workspace(
        identity,
        conversation.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
    )
    leased = workspaces.acquire_worker_lease(
        identity,
        workspace.workspace_id,
        conversation_id=conversation.conversation_id,
        run_id="run-shared-output",
        worker_id="worker-shared-output",
        ttl_seconds=60,
    )
    (provider.root_for(workspace) / "shared.md").write_text("written by shared Run", encoding="utf-8")
    artifact_repository = InMemoryArtifactRepository()
    artifact_service = ArtifactService(artifact_repository, LocalObjectStore(tmp_path / "objects"))
    collector = WorkspaceArtifactCollector(
        workspaces, artifact_service, provider,
        lambda _identity, _profile_id, *, version: profile,
    )

    collection = collector.collect(
        identity,
        workspace_id=workspace.workspace_id,
        conversation_id=conversation.conversation_id,
        workspace_profile_id=profile.profile_id,
        workspace_profile_version=1,
        run_id="run-shared-output",
        worker_id="worker-shared-output",
        fencing_token=leased.lease_fencing_token,
        source_engine="fake",
        publish_artifacts=False,
    )

    assert not collection.failures
    assert collection.manifest_revision == leased.manifest_revision + 1
    assert [item.relative_path for item in workspaces.list_files(identity, conversation.conversation_id)] == [
        "shared.md"
    ]
    assert artifact_repository._artifacts == {}
