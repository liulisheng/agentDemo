from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
from agent_platform.domain.artifacts import ArtifactStatus
from agent_platform.domain.identity import IdentityContext
from agent_platform.infrastructure.artifact_repository import InMemoryArtifactRepository
from agent_platform.infrastructure.workspace_repository import InMemoryConversationWorkspaceRepository
from agent_platform.ports.storage import LocalObjectStore
from agent_platform.ports.workspaces import WorkspaceProfile


def _setup(tmp_path: Path, *, scanner=None):
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset({"admin"}))
    worker = IdentityContext("platform-a", "tenant-a", "worker-a", frozenset({"worker"}), auth_source="worker")
    profile = WorkspaceProfile(
        "workspace-profile", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit", "delete"),
        allowed_extensions=(".txt", ".md", ".json"),
    )
    conversations = ConversationService()
    conversation = conversations.create_conversation(identity, "工作区文件", is_group=False)
    repository = InMemoryConversationWorkspaceRepository()
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    workspace_service = ConversationWorkspaceService(
        repository, conversations, lambda _identity, _profile_id, version: profile,
        storage_provider=provider,
    )
    workspace = workspace_service.ensure_workspace(
        identity, conversation.conversation_id,
        workspace_profile_id=profile.profile_id, workspace_profile_version=1,
    )
    artifact_repository = InMemoryArtifactRepository()
    artifact_service = ArtifactService(artifact_repository, LocalObjectStore(tmp_path / "objects"))
    collector = WorkspaceArtifactCollector(
        workspace_service, artifact_service, provider,
        lambda _identity, _profile_id, version: profile,
        scanner=scanner,
    )
    return identity, worker, profile, conversation, repository, provider, workspace_service, workspace, artifact_repository, artifact_service, collector


def test_workspace_collector_creates_ready_artifact_and_is_idempotent(tmp_path: Path) -> None:
    (
        identity, worker, _profile, conversation, repository, provider, service, workspace,
        artifact_repository, artifact_service, collector,
    ) = _setup(tmp_path)
    root = provider.root_for(workspace)
    (root / "notes.txt").write_text("first version", encoding="utf-8")
    lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-a", worker_id="worker-a", ttl_seconds=60,
    )
    result = collector.collect(
        worker,
        workspace_id=workspace.workspace_id,
        conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id,
        workspace_profile_version=workspace.workspace_profile_version,
        run_id="run-a", worker_id="worker-a", fencing_token=lease.lease_fencing_token,
        source_engine="deepseek_harness",
    )
    assert result.status == "SUCCEEDED"
    assert len(result.artifacts) == 1
    first = result.artifacts[0]
    assert first.status is ArtifactStatus.READY
    assert first.run_id == "run-a"
    assert artifact_service.read_bytes(worker, first.artifact_id) == b"first version"
    entry = repository.list_files(worker, workspace.workspace_id)[0]
    assert entry.artifact_id == first.artifact_id

    service.release_worker_lease(
        worker, workspace.workspace_id, run_id="run-a", worker_id="worker-a",
        fencing_token=lease.lease_fencing_token,
    )
    retry_lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-a", worker_id="worker-a", ttl_seconds=60,
    )
    replay = collector.collect(
        worker,
        workspace_id=workspace.workspace_id,
        conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id,
        workspace_profile_version=workspace.workspace_profile_version,
        run_id="run-a", worker_id="worker-a", fencing_token=retry_lease.lease_fencing_token,
        source_engine="deepseek_harness",
    )
    assert replay.unchanged_files == 1
    assert replay.artifacts == ()
    assert artifact_repository.get_artifact(worker, first.artifact_id).content_sha256 == first.content_sha256


def test_workspace_collector_does_not_create_empty_artifacts(tmp_path: Path) -> None:
    (
        _identity, worker, _profile, conversation, _repository, _provider, service, workspace,
        _artifact_repository, _artifact_service, collector,
    ) = _setup(tmp_path)
    lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-no-files", worker_id="worker-a", ttl_seconds=60,
    )
    result = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id, workspace_profile_version=1,
        run_id="run-no-files", worker_id="worker-a", fencing_token=lease.lease_fencing_token,
        source_engine="fake",
    )
    assert result.status == "SUCCEEDED"
    assert result.artifacts == () and result.unchanged_files == 0


def test_workspace_collector_versions_edits_and_keeps_prior_artifact(tmp_path: Path) -> None:
    (
        _identity, worker, _profile, conversation, repository, provider, service, workspace,
        artifact_repository, artifact_service, collector,
    ) = _setup(tmp_path)
    root = provider.root_for(workspace)
    path = root / "notes.txt"
    path.write_text("version 1", encoding="utf-8")
    lease1 = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-v1", worker_id="worker-a", ttl_seconds=60,
    )
    first_result = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id, workspace_profile_version=1,
        run_id="run-v1", worker_id="worker-a", fencing_token=lease1.lease_fencing_token,
        source_engine="fake",
    )
    first = first_result.artifacts[0]
    service.release_worker_lease(worker, workspace.workspace_id, run_id="run-v1", worker_id="worker-a", fencing_token=lease1.lease_fencing_token)

    path.write_text("version 2", encoding="utf-8")
    lease2 = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-v2", worker_id="worker-b", ttl_seconds=60,
    )
    second_result = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id, workspace_profile_version=1,
        run_id="run-v2", worker_id="worker-b", fencing_token=lease2.lease_fencing_token,
        source_engine="fake",
    )
    second = second_result.artifacts[0]
    assert first.artifact_id != second.artifact_id
    assert artifact_service.read_bytes(worker, first.artifact_id) == b"version 1"
    assert artifact_service.read_bytes(worker, second.artifact_id) == b"version 2"
    assert len(repository.list_files(worker, workspace.workspace_id)) == 1
    assert artifact_repository.get_artifact(worker, first.artifact_id).status is ArtifactStatus.READY


def test_workspace_collector_keeps_good_files_when_one_scan_fails(tmp_path: Path) -> None:
    def scanner(path: str, content: bytes) -> None:
        if path == "bad.json":
            raise ValueError("invalid json")

    (
        _identity, worker, _profile, conversation, _repository, provider, service, workspace,
        artifact_repository, _artifact_service, collector,
    ) = _setup(tmp_path, scanner=scanner)
    root = provider.root_for(workspace)
    (root / "good.txt").write_text("safe", encoding="utf-8")
    (root / "bad.json").write_text("not json", encoding="utf-8")
    lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id=conversation.conversation_id,
        run_id="run-partial", worker_id="worker-a", ttl_seconds=60,
    )
    result = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id=conversation.conversation_id,
        workspace_profile_id=workspace.workspace_profile_id, workspace_profile_version=1,
        run_id="run-partial", worker_id="worker-a", fencing_token=lease.lease_fencing_token,
        source_engine="fake",
    )
    assert result.status == "PARTIAL_FAILED"
    assert [item.status for item in result.artifacts].count(ArtifactStatus.READY) == 1
    assert [item.status for item in result.artifacts].count(ArtifactStatus.FAILED) == 1
    failed = next(item for item in result.artifacts if item.status is ArtifactStatus.FAILED)
    assert artifact_repository.get_artifact(worker, failed.artifact_id).status is ArtifactStatus.FAILED
