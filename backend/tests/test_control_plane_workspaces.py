from dataclasses import replace
from pathlib import Path

from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversation_turns import ConversationTurnService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
from agent_platform.domain.catalog import SkillType
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.identity import IdentityContext
from agent_platform.infrastructure.artifact_repository import InMemoryArtifactRepository
from agent_platform.infrastructure.workspace_repository import (
    InMemoryConversationWorkspaceRepository,
)
from agent_platform.ports.runtime import RuntimeEvent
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
    assert executed.status is RuntimeStatus.CANCELLED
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
