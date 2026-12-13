from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import normalize_workspace_path
from agent_platform.infrastructure.workspace_repository import (
    InMemoryConversationWorkspaceRepository,
)
from agent_platform.ports.workspaces import WorkspaceProfile


def _identity(tenant: str = "tenant-a") -> IdentityContext:
    return IdentityContext("platform-a", tenant, "user-a", frozenset({"TENANT_ADMIN"}))


def _service(*, profile: WorkspaceProfile | None = None, clock=None):
    identity = _identity()
    conversations = ConversationService()
    conversation = conversations.create_conversation(identity, "文件对话", is_group=False)
    profile = profile or WorkspaceProfile(
        "workspace-profile", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit", "delete"),
    )
    repository = InMemoryConversationWorkspaceRepository()
    service = ConversationWorkspaceService(
        repository,
        conversations,
        lambda _identity, profile_id, version: profile
        if profile_id == profile.profile_id and version == 1
        else (_ for _ in ()).throw(DomainError("RESOURCE_NOT_FOUND", "工作区策略不存在")),
        clock=clock,
    )
    workspace = service.ensure_workspace(
        identity, conversation.conversation_id, workspace_profile_id=profile.profile_id,
        workspace_profile_version=1, storage_ref="workspace:opaque-ref",
    )
    return identity, conversations, service, repository, conversation, workspace, profile


def test_workspace_paths_are_normalized_and_reject_host_or_parent_paths() -> None:
    assert normalize_workspace_path("报告/销售摘要.txt") == "报告/销售摘要.txt"
    with pytest.raises(ValueError):
        normalize_workspace_path("/etc/passwd")
    with pytest.raises(ValueError):
        normalize_workspace_path("a/../secret.txt")
    with pytest.raises(ValueError):
        normalize_workspace_path("a\\secret.txt")


def test_single_agent_workspace_lease_and_fencing_protect_file_manifest() -> None:
    now = datetime.now(UTC)
    identity, _, service, _repository, conversation, workspace, _ = _service(clock=lambda: now)
    assert workspace.retention_policy == "conversation"
    leased = service.acquire_lease(
        identity, workspace.workspace_id, run_id="run-1", worker_id="worker-1",
        fencing_token=1, ttl_seconds=60,
    )
    updated = service.record_file(
        identity, workspace.workspace_id, relative_path="reports/result.txt", content=b"v1",
        run_id="run-1", worker_id="worker-1", fencing_token=1,
        expected_revision=leased.manifest_revision, artifact_id="artifact-1",
    )
    assert updated.used_bytes == 2
    assert [item.relative_path for item in service.list_files(identity, conversation.conversation_id)] == [
        "reports/result.txt"
    ]
    with pytest.raises(DomainError, match="fencing token"):
        service.record_file(
            identity, workspace.workspace_id, relative_path="other.txt", content=b"x",
            run_id="run-1", worker_id="worker-1", fencing_token=0,
            expected_revision=updated.manifest_revision,
        )
    released = service.release_lease(
        identity, workspace.workspace_id, run_id="run-1", worker_id="worker-1", fencing_token=1
    )
    assert released.status.value == "READY"


def test_workspace_delete_requires_policy_and_confirmation_then_restores_without_overwrite() -> None:
    now = datetime.now(UTC)
    identity, _, service, _, conversation, workspace, _ = _service(clock=lambda: now)
    leased = service.acquire_lease(
        identity, workspace.workspace_id, run_id="run-2", worker_id="worker-2",
        fencing_token=1, ttl_seconds=60,
    )
    manifest = service.record_file(
        identity, workspace.workspace_id, relative_path="draft.md", content=b"draft",
        run_id="run-2", worker_id="worker-2", fencing_token=1,
        expected_revision=leased.manifest_revision,
    )
    with pytest.raises(DomainError, match="必须确认"):
        service.delete_file(
            identity, workspace.workspace_id, "draft.md", run_id="run-2", worker_id="worker-2",
            fencing_token=1, expected_revision=manifest.manifest_revision, confirmed=False,
        )
    tombstone = service.delete_file(
        identity, workspace.workspace_id, "draft.md", run_id="run-2", worker_id="worker-2",
        fencing_token=1, expected_revision=manifest.manifest_revision, confirmed=True,
    )
    assert tombstone.state.value == "TOMBSTONED"
    assert tombstone.delete_expires_at == now + timedelta(days=7)
    assert service.list_files(identity, conversation.conversation_id) == ()
    restored = service.restore_file(
        identity, workspace.workspace_id, "draft.md", run_id="run-2", worker_id="worker-2",
        fencing_token=1, expected_revision=manifest.manifest_revision + 1,
    )
    assert restored.state.value == "ACTIVE"
    assert restored.relative_path == "draft.md"


def test_delete_policy_is_separate_and_cannot_escape_current_workspace() -> None:
    profile = WorkspaceProfile(
        "no-delete", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit"),
    )
    identity, _, service, _, _, workspace, _ = _service(profile=profile)
    leased = service.acquire_lease(
        identity, workspace.workspace_id, run_id="run-3", worker_id="worker-3",
        fencing_token=1, ttl_seconds=60,
    )
    with pytest.raises(DomainError, match="删除工作区文件的权限未启用"):
        service.delete_file(
            identity, workspace.workspace_id, "../other.txt", run_id="run-3", worker_id="worker-3",
            fencing_token=1, expected_revision=leased.manifest_revision, confirmed=True,
        )


def test_workspace_lease_excludes_other_worker_and_stale_run_after_reclaim() -> None:
    now = datetime.now(UTC)
    identity, _, service, repository, _, workspace, _ = _service(clock=lambda: now)
    first = repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-old", worker_id="worker-old",
        fencing_token=1, expires_at=now + timedelta(seconds=60),
    )
    with pytest.raises(DomainError, match="正由其他 Run 使用"):
        repository.acquire_lease(
            identity, workspace.workspace_id, run_id="run-new", worker_id="worker-new",
            fencing_token=2, expires_at=now + timedelta(seconds=60),
        )
    # 模拟原 Worker 租约到期后 Scheduler 以更大的 fencing token 接管。
    repository._workspaces[(identity.platform_id, identity.tenant_id, workspace.workspace_id)] = replace(
        first, lease_expires_at=now - timedelta(seconds=1)
    )
    repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-new", worker_id="worker-new",
        fencing_token=2, expires_at=now + timedelta(seconds=60),
    )
    with pytest.raises(DomainError, match="fencing token"):
        service.record_file(
            identity, workspace.workspace_id, relative_path="stale.txt", content=b"old",
            run_id="run-old", worker_id="worker-old", fencing_token=1,
            expected_revision=first.manifest_revision,
        )


def test_workspace_tombstone_expiry_prevents_restore() -> None:
    now = datetime.now(UTC)
    identity, _, service, repository, _, workspace, _ = _service(clock=lambda: now)
    leased = service.acquire_lease(
        identity, workspace.workspace_id, run_id="run-expire", worker_id="worker-expire",
        fencing_token=1, ttl_seconds=60,
    )
    manifest = service.record_file(
        identity, workspace.workspace_id, relative_path="old.txt", content=b"old",
        run_id="run-expire", worker_id="worker-expire", fencing_token=1,
        expected_revision=leased.manifest_revision,
    )
    repository.tombstone_file(
        identity, workspace.workspace_id, "old.txt", expected_revision=manifest.manifest_revision,
        run_id="run-expire", worker_id="worker-expire", fencing_token=1,
        expires_at=now + timedelta(days=7), now=now,
    )
    repository.expire_tombstones(identity, workspace.workspace_id, now=now + timedelta(days=8))
    with pytest.raises(DomainError, match="不在可恢复期限"):
        service.restore_file(
            identity, workspace.workspace_id, "old.txt", run_id="run-expire",
            worker_id="worker-expire", fencing_token=1,
            expected_revision=manifest.manifest_revision + 1,
        )


def test_nonparticipant_cannot_list_workspace_files() -> None:
    _, _, service, _, conversation, _, _ = _service()
    outsider = IdentityContext("platform-a", "tenant-a", "user-outsider", frozenset({"MEMBER"}))
    with pytest.raises(DomainError, match="会话不存在"):
        service.list_files(outsider, conversation.conversation_id)


def test_workspace_quota_and_cross_tenant_reads_fail_closed() -> None:
    profile = WorkspaceProfile(
        "small", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit"), max_file_bytes=2,
        max_files=1, max_total_bytes=2,
    )
    identity, _, service, repository, _conversation, workspace, _ = _service(profile=profile)
    leased = service.acquire_lease(
        identity, workspace.workspace_id, run_id="run-4", worker_id="worker-4",
        fencing_token=1, ttl_seconds=60,
    )
    with pytest.raises(DomainError, match="单文件超过"):
        service.record_file(
            identity, workspace.workspace_id, relative_path="oversize.txt", content=b"abc",
            run_id="run-4", worker_id="worker-4", fencing_token=1,
            expected_revision=leased.manifest_revision,
        )
    with pytest.raises(DomainError):
        repository.get_workspace(_identity("tenant-b"), workspace.workspace_id)


def test_team_conversation_cannot_receive_a_file_workspace() -> None:
    identity = _identity()
    conversations = ConversationService()
    group = conversations.create_conversation(identity, "团队", is_group=True, conversation_mode="TEAM")
    profile = WorkspaceProfile("file-workspace", mode="persistent", files=True, persistent=True)
    service = ConversationWorkspaceService(
        InMemoryConversationWorkspaceRepository(), conversations, lambda *_: profile,
    )
    with pytest.raises(DomainError, match="只支持单员工"):
        service.ensure_workspace(
            identity, group.conversation_id, workspace_profile_id=profile.profile_id,
            workspace_profile_version=1, storage_ref="workspace:opaque",
        )
