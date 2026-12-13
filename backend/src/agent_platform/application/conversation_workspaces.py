"""为单员工 Conversation 提供固定策略、隔离租约和文件清单操作。"""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from agent_platform.domain.common import DomainError
from agent_platform.domain.conversations import ConversationMode
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import (
    ConversationWorkspace,
    WorkspaceFileEntry,
    normalize_workspace_path,
)
from agent_platform.ports.conversation_repository import ConversationRepository
from agent_platform.ports.workspace_repository import ConversationWorkspaceRepository
from agent_platform.ports.workspaces import WorkspaceMode, WorkspaceProfile


class ConversationWorkspaceService:
    """校验租户/参与者和 Run 租约后维护工作区策略与文件状态。"""

    def __init__(
        self,
        repository: ConversationWorkspaceRepository,
        conversations: ConversationRepository,
        profile_lookup: Callable[[IdentityContext, str, int], WorkspaceProfile],
        *,
        clock: Callable[[], datetime] | None = None,
        storage_provider=None,
    ) -> None:
        self._repository = repository
        self._conversations = conversations
        self._profile_lookup = profile_lookup
        self._clock = clock or (lambda: datetime.now(UTC))
        self._storage_provider = storage_provider

    def ensure_workspace(
        self,
        identity: IdentityContext,
        conversation_id: str,
        *,
        workspace_profile_id: str,
        workspace_profile_version: int,
        storage_ref: str | None = None,
    ) -> ConversationWorkspace:
        conversation = self._conversations.get_conversation(identity, conversation_id)
        if conversation.conversation_mode is not ConversationMode.SINGLE_AGENT:
            raise DomainError("WORKSPACE_MODE_UNSUPPORTED", "本期只支持单员工 Conversation 工作区")
        profile = self._profile_lookup(
            identity, workspace_profile_id, version=workspace_profile_version
        )
        self._validate_profile(profile)
        existing = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if existing is not None:
            if (
                existing.workspace_profile_id != workspace_profile_id
                or existing.workspace_profile_version != workspace_profile_version
            ):
                raise DomainError("WORKSPACE_POLICY_CONFLICT", "既有 Conversation 工作区策略已固定；请创建新会话")
            return existing
        retention = "conversation" if profile.persistent or profile.mode is WorkspaceMode.PERSISTENT else "session"
        expires_at = None if retention == "conversation" else self._clock() + timedelta(hours=24)
        workspace = ConversationWorkspace.new(
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            conversation_id=conversation_id,
            profile_id=workspace_profile_id,
            profile_version=workspace_profile_version,
            mode="persistent" if retention == "conversation" else "ephemeral",
            retention_policy=retention,
            storage_ref=storage_ref or "workspace:pending",
            quota_bytes=profile.max_total_bytes,
            quota_files=profile.max_files,
            expires_at=expires_at,
        )
        if self._storage_provider is not None:
            storage_ref = self._storage_provider.create(workspace)
            workspace = replace(workspace, storage_ref=storage_ref)
        elif storage_ref is None:
            raise DomainError("WORKSPACE_PROVIDER_UNAVAILABLE", "未配置工作区存储 Provider")
        self._repository.create_workspace(identity, workspace)
        # 并发创建时仓储保持唯一约束，再读回赢得创建的固定版本。
        resolved = self._repository.get_workspace_for_conversation(identity, conversation_id) or workspace
        if (
            resolved.workspace_profile_id != workspace_profile_id
            or resolved.workspace_profile_version != workspace_profile_version
        ):
            if self._storage_provider is not None and resolved.workspace_id != workspace.workspace_id:
                discard = getattr(self._storage_provider, "discard_unreferenced", None)
                if callable(discard):
                    discard(workspace)
            raise DomainError("WORKSPACE_POLICY_CONFLICT", "并发创建已固定其他工作区策略")
        if resolved.workspace_id != workspace.workspace_id and self._storage_provider is not None:
            discard = getattr(self._storage_provider, "discard_unreferenced", None)
            if callable(discard):
                discard(workspace)
        return resolved

    def acquire_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        ttl_seconds: int,
    ) -> ConversationWorkspace:
        if ttl_seconds < 1 or ttl_seconds > 3600:
            raise DomainError("WORKSPACE_LEASE_INVALID", "工作区租约时长无效")
        workspace = self._repository.get_workspace(identity, workspace_id)
        # 每次获取租约都重新验证 Conversation 参与权，不能只信任 opaque ref。
        self._conversations.get_conversation(identity, workspace.conversation_id)
        return self._repository.acquire_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=self._clock() + timedelta(seconds=ttl_seconds),
        )

    def release_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        return self._repository.release_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )

    def acquire_worker_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        conversation_id: str,
        run_id: str,
        worker_id: str,
        ttl_seconds: int,
    ) -> ConversationWorkspace:
        """为 ControlPlane 已授权的 Run 分配单调递增 Workspace fencing token。"""
        if ttl_seconds < 1 or ttl_seconds > 3600:
            raise DomainError("WORKSPACE_LEASE_INVALID", "工作区租约时长无效")
        workspace = self._repository.get_workspace(identity, workspace_id)
        if workspace.conversation_id != conversation_id:
            raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
        token = workspace.lease_fencing_token + 1
        leased = self._repository.acquire_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=token,
            expires_at=self._clock() + timedelta(seconds=ttl_seconds),
        )
        if self._storage_provider is not None:
            try:
                self._storage_provider.write_lease_state(leased)
            except Exception as error:
                self._repository.release_lease(
                    identity, workspace_id, run_id=run_id, worker_id=worker_id,
                    fencing_token=leased.lease_fencing_token,
                )
                raise DomainError("WORKSPACE_UNAVAILABLE", "工作区租约未能同步到执行环境") from error
        return leased

    def release_worker_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        released = self._repository.release_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )
        if self._storage_provider is not None:
            self._storage_provider.write_lease_state(released)
        return released

    def validate_run_workspace(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        conversation_id: str,
        workspace_profile_id: str,
        workspace_profile_version: int,
    ) -> ConversationWorkspace:
        """Worker 装配 Runtime 前校验 RunSnapshot 固定的租户、Conversation 和 Profile 引用。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        if (
            workspace.conversation_id != conversation_id
            or workspace.workspace_profile_id != workspace_profile_id
            or workspace.workspace_profile_version != workspace_profile_version
        ):
            raise DomainError("WORKSPACE_SNAPSHOT_MISMATCH", "RunSnapshot 与 Conversation 工作区不一致")
        return workspace

    def list_files(
        self, identity: IdentityContext, conversation_id: str, *, include_deleted: bool = False
    ) -> tuple[WorkspaceFileEntry, ...]:
        self._conversations.get_conversation(identity, conversation_id)
        workspace = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if workspace is None:
            return ()
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "read" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权读取文件")
        if include_deleted and "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权查看删除区")
        return self._repository.list_files(identity, workspace.workspace_id, include_deleted=include_deleted)

    def get_context(
        self, identity: IdentityContext, conversation_id: str
    ) -> tuple[ConversationWorkspace | None, WorkspaceProfile | None]:
        """读取当前参与者可见的 Workspace/Profile 状态，不返回宿主路径。"""

        self._conversations.get_conversation(identity, conversation_id)
        workspace = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if workspace is None:
            return None, None
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        return workspace, profile

    def list_files_for_run(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        include_deleted: bool = False,
    ) -> tuple[WorkspaceFileEntry, ...]:
        """Worker Collector 在有效 fencing lease 内读取清单，不授予用户额外 read Tool。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        if (
            workspace.status.value != "LEASED"
            or workspace.lease_run_id != run_id
            or workspace.lease_worker_id != worker_id
            or workspace.lease_fencing_token != fencing_token
            or workspace.lease_expires_at is None
            or workspace.lease_expires_at <= self._clock()
        ):
            raise DomainError("WORKSPACE_STALE_FENCE", "Workspace Collector 租约或 fencing token 已失效")
        return self._repository.list_files(identity, workspace_id, include_deleted=include_deleted)

    def record_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        relative_path: str,
        content: bytes,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        artifact_id: str | None = None,
        mime_type: str | None = None,
    ) -> ConversationWorkspace:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        path = normalize_workspace_path(relative_path)
        suffix = ("." + path.rsplit(".", 1)[-1].casefold()) if "." in path.rsplit("/", 1)[-1] else ""
        if suffix not in profile.allowed_extensions:
            raise DomainError("WORKSPACE_FILE_TYPE_DENIED", "此文件类型不在工作区允许范围内")
        if len(content) > profile.max_file_bytes:
            raise DomainError("WORKSPACE_QUOTA_EXCEEDED", "单文件超过工作区大小上限")
        existing = next(
            (item for item in self._repository.list_files(identity, workspace_id)
             if item.relative_path == path),
            None,
        )
        operation = "edit" if existing is not None else "create"
        if operation not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权此文件操作")
        detected_mime = mime_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        file_entry = WorkspaceFileEntry(
            file_id=existing.file_id if existing is not None else WorkspaceFileEntry.new(
                workspace_id, path, detected_mime, len(content), hashlib.sha256(content).hexdigest(),
                artifact_id=artifact_id, source_run_id=run_id,
            ).file_id,
            workspace_id=workspace_id,
            relative_path=path,
            mime_type=detected_mime,
            size_bytes=len(content),
            content_sha256=hashlib.sha256(content).hexdigest(),
            artifact_id=artifact_id,
            source_run_id=run_id,
        )
        return self._repository.upsert_file(
            identity, workspace_id, file_entry,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )

    def delete_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        confirmed: bool,
    ) -> WorkspaceFileEntry:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "删除工作区文件的权限未启用")
        if not confirmed:
            raise DomainError("WORKSPACE_DELETE_CONFIRMATION_REQUIRED", "删除前必须确认具体文件")
        now = self._clock()
        entry, _ = self._repository.tombstone_file(
            identity, workspace_id, relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=now + timedelta(days=profile.delete_recovery_days),
            now=now,
        )
        return entry

    def record_tool_deletion(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        deleted_at: datetime,
        delete_expires_at: datetime,
    ) -> WorkspaceFileEntry:
        """把已由受限 Workspace Tool 软删除的文件同步为数据库 tombstone。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "删除工作区文件的权限未启用")
        entry, _ = self._repository.tombstone_file(
            identity,
            workspace_id,
            relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=delete_expires_at,
            now=deleted_at,
        )
        return entry

    def restore_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
    ) -> WorkspaceFileEntry:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if not ({"create", "edit"} & set(profile.file_operations or ())):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略不允许恢复文件")
        entry, _ = self._repository.restore_file(
            identity, workspace_id, relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            now=self._clock(),
        )
        return entry

    @staticmethod
    def _validate_profile(profile: WorkspaceProfile) -> None:
        if not profile.files or not profile.file_operations:
            raise DomainError("WORKSPACE_POLICY_DISABLED", "工作区文件能力未启用")
        if WorkspaceMode(profile.mode) is WorkspaceMode.NO_FILES:
            raise DomainError("WORKSPACE_POLICY_INVALID", "no-files 策略不能绑定文件工作区")
